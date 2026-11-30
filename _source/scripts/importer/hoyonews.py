"""Read domestic HoyoNews channels and keep the original publisher's article URL."""

import asyncio
import html
import json
import re
from datetime import datetime
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .campaigns import campaign_type
from .year_sources import BEIJING, read_json, write_json

HOME = "https://news.hk4e.com/"
API = "https://news-api.amarea.cn/news/"
GIDS = {
    "genshin": 2,
    "starrail": 6,
    "honkai3": 1,
    "zzz": 8,
    "wd": 4,
    "honkai2": 3,
    "planet": 10,
    "hna": 9,
    "nodusfall": 11,
}
ARCHIVE_TITLE = re.compile(r"网页活动|分享H5|H5活动|网页小游戏|网页互动|网页游戏", re.I)
APPS = {
    1: "b9d5f96cd69047eb",
    2: "16471662a82d418a",
    6: "1963de8dc19e461c",
    8: "706fd13a87294881",
    10: "26702175a73c4f67",
    11: "24e9cffb534749ad",
}


async def original_body(client, key, row, gid):
    channel = key.split(".", 1)[1].split("-", 1)[0]
    ident = str(row["remoteId"])
    if channel.startswith("web_cn") and (gid in APPS or gid == 4):
        endpoint = (
            "https://act-api-takumi-static.mihoyo.com/content_v2_user/app/"
            + APPS[gid]
            + "/getContent"
            if gid in APPS
            else "https://wd.mihoyo.com/content_v2/getContent"
        )
        params = {"iInfoId": ident, "sLangKey": "zh-cn", "iAround": 0}
        if gid == 4:
            params["iAppId"] = 15
        response = await client.get(endpoint, params=params)
        data = response.json().get("data") or {}
        if str(data.get("iInfoId")) == ident:
            fields = [data.get("sContent") or "", html.escape(data.get("sUrl") or "")]
            if channel == "web_cn_video":
                ext = json.loads(data.get("sExt") or "{}")
                for video in ext.get("video-url", []):
                    if video.get("url"):
                        fields.append(html.escape(video["url"]))
            if any(fields):
                return " ".join(fields)
    if channel.startswith("bbs_cn_"):
        response = await client.get(
            "https://bbs-api.miyoushe.com/post/wapi/getPostFull",
            params={"post_id": ident},
            headers={"Referer": "https://www.miyoushe.com/"},
        )
        post = (response.json().get("data") or {}).get("post", {}).get("post", {})
        if str(post.get("post_id")) == ident:
            from .news import miyoushe_body

            return miyoushe_body(post) or post.get("content") or ""
    if channel.startswith("bilibili"):
        url = "https://www.bilibili.com/opus/" + ident
        response = await client.get(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        body = soup.select_one(".opus-module-content")
        if body:
            for tag in body.select("a[href],img[src]"):
                attr = "href" if tag.name == "a" else "src"
                tag[attr] = urljoin(url, tag[attr])
            return str(body)
    return None


def channels(text):
    starts = list(re.finditer(r"(\w+):\{displayName:`[^`]+`,channels:\{", text))
    found = {}
    for i, match in enumerate(starts):
        if match[1] not in GIDS:
            if match[1] in {"mihoyo", "dby"}:
                continue
            raise ValueError(f"发现待映射的游戏栏目：{match[1]}")
        part = text[
            match.end() : starts[i + 1].start() if i + 1 < len(starts) else len(text)
        ]
        for channel in re.finditer(
            r"(\w+):\{([^{}]*?apiBase:X\.CN[^{}]*?newsDetailLink:`([^`]+)`)", part
        ):
            name, link = channel[1], channel[3]
            if name not in {
                "web_cn",
                "web_cn_video",
                "bbs_cn_all",
                "bbs_cn_1",
                "bbs_cn_2",
                "bbs_cn_3",
                "bbs_wiki",
            } and not re.fullmatch(r"bilibili(?:_\w+)?", name):
                raise ValueError(f"未映射的国内栏目 {match[1]}.{name}")
            found[f"{match[1]}.{name}"] = (GIDS[match[1]], link)
    if {gid for gid, _ in found.values()} != set(GIDS.values()):
        raise ValueError("HoyoNews 栏目配置不完整")
    return found


async def get(client, url):
    for attempt in range(3):
        try:
            response = await client.get(url)
            response.raise_for_status()
            return response
        except httpx.HTTPError:
            if attempt == 2:
                raise
            await asyncio.sleep(1 + attempt)


def article(row, content, gid, template, day):
    soup = BeautifulSoup(content, "html.parser")
    operations = []
    for tag in soup.select("a[href],img[src]"):
        if tag.name == "img":
            operations.append({"insert": {"image": tag["src"]}})
        else:
            operations.append(
                {
                    "insert": tag.get_text(strip=True),
                    "attributes": {"link": tag["href"]},
                }
            )
    return {
        "gid": gid,
        "region": "cn",
        "postId": row["key"],
        "date": day,
        "title": row["title"],
        "cover": (row.get("coverUrl") or "").replace("http://", "https://", 1),
        "structured": json.dumps(operations, ensure_ascii=False),
        "snippet": soup.get_text(" ", strip=True),
        "article": template.replace("{id}", str(row["remoteId"])),
        "category": 0,
        "meta": {},
        "link": "",
    }


async def supplement(cache, rows, through, reuse_errors=False):
    folder = cache / "hoyonews"
    seen_articles = {r["article"] for r in rows.values() if r.get("structured")}
    audit = {}
    pending = {}
    annual_rows = {}
    sem = asyncio.Semaphore(8)
    async with httpx.AsyncClient(
        timeout=12, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}
    ) as client:
        config_path = folder / ("config-" + through + ".json")
        config = read_json(config_path)
        if not config:
            soup = BeautifulSoup((await get(client, HOME)).text, "html.parser")
            script = soup.select_one('script[src*="assets/index-"]')["src"]
            config = channels((await get(client, urljoin(HOME, script))).text)
            write_json(config_path, config)

        async def listing(key, gid, template):
            dest = folder / "lists" / (key + ".json")
            saved = read_json(dest, {})
            if saved.get("through") != through:
                async with sem:
                    payload = (await get(client, API + key)).json()["data"]
                if (
                    not isinstance(payload.get("list"), list)
                    or key not in (payload.get("include") or [])
                    and not key.endswith(".bbs_cn_all")
                ):
                    raise ValueError("栏目返回异常：" + key)
                saved = {
                    "through": through,
                    "rows": payload["list"],
                    "lastSync": payload.get("lastSync"),
                }
                write_json(dest, saved)
            dates = []
            ids = set()
            for entry in saved["rows"]:
                stamp = entry.get("startTime")
                if not stamp:
                    continue
                day = (
                    datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    .astimezone(BEIJING)
                    .date()
                    .isoformat()
                )
                dates.append(day)
                historical = (
                    day < through[:4] + "-01-01"
                    and gid != 2
                    and ARCHIVE_TITLE.search(entry["title"])
                )
                if not (through[:4] + "-01-01" <= day <= through or historical):
                    continue
                if not historical:
                    ids.add(entry["key"])
                source = template.replace("{id}", str(entry["remoteId"]))
                if not historical:
                    annual_rows[(gid, source)] = {
                        "gid": gid,
                        "article": source,
                        "title": entry["title"],
                        "date": day,
                        "key": entry["key"],
                    }
                if source not in seen_articles or historical:
                    pending.setdefault(entry["key"], (entry, gid, template, day))
            audit[key] = {
                "gameId": gid,
                "inYear": len(ids),
                "listed": len(saved["rows"]),
                "oldest": min(dates, default=""),
                "latest": max(dates, default=""),
                "lastSync": saved.get("lastSync"),
            }

        await asyncio.gather(*(listing(k, *info) for k, info in config.items()))
        write_json(folder / "channels.json", audit)
        print(
            f"HoyoNews 国内栏目 {len(config)} 个，待核对正文 {len(pending)} 篇",
            flush=True,
        )
        errors = {}
        previous_errors = read_json(folder / "errors.json", {}) if reuse_errors else {}

        async def detail(key, entry, gid, template, day):
            dest = folder / "details" / (key + ".json")
            row = read_json(dest)
            if not row and key in previous_errors:
                errors[key] = previous_errors[key]
                return
            if not row:
                try:
                    async with sem:
                        try:
                            content = await original_body(client, key, entry, gid)
                        except (httpx.HTTPError, ValueError, KeyError):
                            content = None
                        if content is None:
                            payload = (
                                await client.get(API + "detail/" + key)
                            ).json().get("data") or {}
                            if payload.get("key") != key or not isinstance(
                                payload.get("content"), str
                            ):
                                raise ValueError("正文或原文编号缺失")
                            content = payload["content"]
                    row = article(entry, content, gid, template, day)
                    write_json(dest, row)
                except (httpx.HTTPError, ValueError) as exc:
                    errors[key] = str(exc)[:150]
                    return
            if day[:4] < through[:4]:
                row["historicalWebActivity"] = True
            rows[("hoyonews", gid, key)] = row

        await asyncio.gather(*(detail(k, *args) for k, args in pending.items()))
        write_json(folder / "errors.json", errors)
        covered = seen_articles | {
            r["article"] for k, r in rows.items() if k[0] == "hoyonews"
        }
        gaps = sorted(
            (r for r in annual_rows.values() if r["article"] not in covered),
            key=lambda r: (r["gid"], r["date"], r["article"]),
        )
        searches = await search_gaps(client, folder, gaps, rows, through)
        for entry in gaps:
            if not entry.get("matchedTerms") and campaign_type(entry):
                rows[("title", entry["gid"], entry["key"])] = {
                    **entry,
                    "region": "cn",
                    "postId": entry["key"],
                    "structured": "",
                    "snippet": "",
                    "cover": "",
                    "meta": {},
                    "link": "",
                    "titleOnly": True,
                }
        write_json(
            folder / "coverage.json",
            {
                "byGame": {
                    str(g): {
                        "listed": sum(r["gid"] == g for r in annual_rows.values()),
                        "unread": sum(r["gid"] == g for r in gaps),
                    }
                    for g in GIDS.values()
                },
                "unread": gaps,
                "search": searches,
            },
        )


async def search_gaps(client, folder, gaps, rows, through):
    by_key = {r["key"]: r for r in gaps}
    terms = (
        "网页活动",
        "网页小游戏",
        "H5",
        "联名",
        "联动",
        "小程序",
        "年度回顾",
        "act.mihoyo.com",
    )
    sem = asyncio.Semaphore(3)

    async def search(source, idx, term):
        path = folder / "search" / through / (source + f"-{idx}.json")
        data = read_json(path)
        if data is None:
            async with sem:
                try:
                    response = await client.post(
                        API + source + "/search", json={"query": term}
                    )
                    response.raise_for_status()
                    data = response.json()["data"]["list"]
                    if not isinstance(data, list):
                        raise ValueError("返回格式异常")
                    write_json(path, data)
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    return False
        for hit in data:
            key = str(hit.get("sourceKey")) + "-" + str(hit.get("remoteId"))
            if key not in by_key:
                continue
            original = by_key[key]
            excerpt = BeautifulSoup(
                (hit.get("matches") or {}).get("content") or "", "html.parser"
            ).get_text()
            if term.lower() not in (original["title"] + " " + excerpt).lower():
                continue
            original.setdefault("matchedTerms", []).append(term)
            record_key = ("search", original["gid"], key)
            if record_key not in rows:
                rows[record_key] = {
                    **original,
                    "region": "cn",
                    "postId": key,
                    "cover": "",
                    "structured": "",
                    "snippet": "",
                    "link": "",
                    "meta": {},
                    "excerptOnly": True,
                }
            rows[record_key]["snippet"] += " " + excerpt
        return True

    jobs = [
        search(source, i, term)
        for source in sorted({k.split("-")[0] for k in by_key})
        for i, term in enumerate(terms)
    ]
    results = await asyncio.gather(*jobs)
    return {
        "queries": len(results),
        "successful": sum(results),
        "matched": sum("matchedTerms" in r for r in gaps),
    }


async def gakuen_notices(cache, rows, through):
    # This legacy public site returns four fixed-size lists, not a full-year archive.
    folder = cache / "gakuen"
    base = "https://www.benghuai.com/news/"
    async with httpx.AsyncClient(
        timeout=15, headers={"Referer": base, "X-Requested-With": "XMLHttpRequest"}
    ) as client:
        index_path = folder / ("lists-" + through + ".json")
        lists = read_json(index_path)
        if not lists:
            response = await client.post(base + "getNotice")
            response.raise_for_status()
            lists = response.json()["data"]
            write_json(index_path, lists)
        selected = {
            str(row["id"]): row
            for items in lists.values()
            for row in items
            if through[:4] + "-01-01" <= row["time"][:10] <= through
        }
        sem = asyncio.Semaphore(4)
        errors = {}

        async def detail(ident, info):
            path = folder / (ident + ".json")
            row = read_json(path)
            if not row:
                async with sem:
                    try:
                        response = await client.post(
                            base + "getNoticeByID", params={"id": ident}
                        )
                        response.raise_for_status()
                        notice = response.json()["data"]
                        if str(notice["id"]) != ident:
                            raise ValueError("原公告编号不符")
                        entry = {
                            "key": "bh2-site-" + ident,
                            "remoteId": ident,
                            "title": info["title"],
                            "coverUrl": notice.get("banner_src_url") or "",
                        }
                        row = article(
                            entry,
                            notice["text"],
                            3,
                            base + "?para=1_{id}",
                            info["time"][:10],
                        )
                        write_json(path, row)
                    except (httpx.HTTPError, ValueError, KeyError) as exc:
                        errors[ident] = str(exc)[:120]
                        return
            rows[("gakuen", 3, ident)] = row

        await asyncio.gather(*(detail(k, v) for k, v in selected.items()))
        write_json(
            folder / "coverage.json",
            {
                "inYear": len(selected),
                "read": len(selected) - len(errors),
                "errors": errors,
                "oldestByTab": {
                    k: min((r["time"][:10] for r in items), default="")
                    for k, items in lists.items()
                },
            },
        )
        directory = "https://www.benghuai.com/collaboration/"
        soup = BeautifulSoup((await get(client, directory)).content, "html.parser")
        urls = sorted(
            {
                urljoin(directory, a["href"].strip()).replace("http://", "https://", 1)
                for a in soup.select("a.collaboration-title[href]")
                if a["href"].strip()
            }
        )
        if not urls:
            raise ValueError("崩坏学园2官网联动列表未返回入口")
        children = []
        for url in urls:
            title = ""
            try:
                response = await client.get(url)
                if response.is_success:
                    page = BeautifulSoup(response.content, "html.parser")
                    title = page.title.get_text(strip=True) if page.title else ""
            except httpx.HTTPError:
                pass
            children.append(
                {
                    "url": url,
                    "title": title or "崩坏学园2联动专题",
                    "article": directory,
                }
            )
        write_json(folder / "collaborations.json", children)
