"""Build a reproducible inventory of public web entry points for a calendar year."""

import argparse
import asyncio
import html
import re
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from importer.campaigns import article_text, campaign_type, posters
from importer.hoyonews import gakuen_notices, supplement
from importer.news import delta_blocks
from importer.public_data import strip_private_parameters
from importer.urls import http_url, partner_host
from importer.year_sources import (
    GAMES,
    article_url,
    harvest,
    local_day,
    public_json,
    read_json,
    write_json,
)

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = {
    1: [73565430, 73565533, 50111872],
    2: [
        75276539,
        75276545,
        76387920,
        75276550,
        378227958,
        378235014,
        218080295,
        152039070,
        384454482,
        75276557,
        80823443,
    ],
    3: [80823516, 75638713, 75638714],
    4: [76089447, 76089446, 374715372, 103083110],
    6: [288909600, 288909601, 80823548, 378227948, 288909603, 378227966],
    8: [152039148, 152039149, 152039072, 378227983, 378227984],
    9: [448340772, 456245282],
    10: [378227988, 378227989, 378227970],
}
PORTALS = {
    1: "https://www.bh3.com/",
    2: "https://ys.mihoyo.com/main/",
    3: "https://www.benghuai.com/",
    4: "https://wd.mihoyo.com/",
    6: "https://sr.mihoyo.com/",
    8: "https://zzz.mihoyo.com/",
    9: "https://yyjl.mihoyo.com/",
    10: "https://planet.mihoyo.com/",
    11: "https://nodusfall.mihoyo.com/",
}
PAGES = {**{g: v[1] for g, v in GAMES.items()}, 11: "源初之结"}
HINT = re.compile(
    r"网页|H5|互动|官网|专题|展示页|角色展示|预约|招募|回归|周年|在线|图鉴|档案馆|音乐会|web\s?event|website|interactive|mini.?game|pre.?regist|special (?:event|page|program)|check.in|anniversary|returning|exhibition|showcase",
    re.I,
)
VERSION = re.compile(
    r"(?<![\d.])(\d{1,2}\.\d{1,2})(?=\s*版本)|(?:Version|Ver\.)\s*(\d{1,2}\.\d{1,2})(?![\d.])|「(月之[一二三四五六七八])」",
    re.I,
)
RELEASE = re.compile(
    r"更新(?:说明|公告)|停服更新|版本更新丨|Version .*Update Details", re.I
)
SKIP_HOST = {
    "bbs.mihoyo.com",
    "www.miyoushe.com",
    "m.miyoushe.com",
    "www.hoyolab.com",
    "account.mihoyo.com",
    "user.mihoyo.com",
    "api-takumi.mihoyo.com",
    "account.hoyoverse.com",
    "launcher.mihoyo.com",
}
URLS = re.compile(r'https?://[^\s<>"\\\x00-\x1f，。；！？、【】（）《》「」『』“”\u200b]+', re.I)


def identity(url):
    p = urlsplit(strip_private_parameters(url))
    keys = [
        (k, v)
        for k, v in parse_qsl(p.query)
        if k
        not in (
            "lang",
            "mode",
            "win_mode",
            "game_biz",
            "source",
            "from",
            "share_from",
            "auth_appid",
        )
        and not k.startswith(("utm_", "mhy_", "mys_", "bbs_", "hyl_"))
    ]
    path = p.path.removesuffix("/index.html").rstrip("/")
    return urlunsplit(
        (
            "https",
            p.netloc.lower(),
            path,
            urlencode(sorted(keys)),
            p.fragment if p.fragment.startswith("/") else "",
        )
    )


def page_url(raw):
    raw = strip_private_parameters(raw)
    raw = html.unescape(raw).strip().rstrip("。,，）)>→")
    short = re.match(r"^(https?://mhyurl\.cn/[A-Za-z0-9]+)(?=[\u3400-\u9fff]|&(?:utm_|mhy_|mys_))", raw, re.I)
    if short:
        raw = short[1]
    url = http_url(raw)
    if not url:
        return None
    p = urlsplit(url)
    if partner_host(p.hostname) and (
        p.path.startswith(("/video/", "/space/", "/read/"))
        or p.hostname.startswith(("space.", "live.", "passport.", "login."))
    ):
        return None
    if (
        p.hostname.endswith((".hoyoverse.com", ".hoyolab.com"))
        or p.hostname == "hoyo.link"
        or re.search(
            r"(?:^|_)(?:os|global)(?:_|$)",
            dict(parse_qsl(p.query)).get("game_biz", ""),
            re.I,
        )
        or p.hostname.startswith("webstatic-sea.")
    ):
        return None
    asset_entry = bool(re.search(r"\.(?:json|js|mjs|atlas|skel|bytes)$", p.path, re.I))
    if (
        p.hostname in SKIP_HOST
        or p.hostname.startswith(("prod-vod", "vod-", "pay."))
        or re.search(
            r"\.(?:png|jpe?g|gif|webp|svg|avif|ico|zip|apk|mp[34]|pdf|css|exe|ogg)(?:$|/)",
            p.path,
            re.I,
        )
    ):
        return None
    if any(
        s in p.path.lower()
        for s in (
            "/redir",
            "/redirect",
            "/article/",
            "/news/detail/",
            "/privacy",
            "/agreement",
            "/payment",
            "/login",
            "/account/",
        )
    ):
        return None
    if p.hostname.startswith(
        (
            "upload",
            "fastcdn",
            "api-",
            "bbs-api",
            "log-",
            "download",
            "sdk",
            "webstatic-sea",
        )
    ) and not (asset_entry or "/event/" in p.path or "/puzzle/" in p.path):
        return None
    return url + (
        "#" + urlsplit(raw).fragment if urlsplit(raw).fragment.startswith("/") else ""
    )


def delta_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for field, child in value.items():
            # delta_blocks yields the decoded operations from each nested fold.
            if field != "fold":
                yield from delta_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from delta_strings(child)


def linked(row):
    structured = row.get("structured") or ""
    blocks = list(delta_blocks(structured))
    parts = list(delta_strings(blocks)) if blocks else [structured]
    parts.extend((row.get("link") or "", row.get("snippet") or ""))
    raw = URLS.findall(html.unescape(" ".join(parts)).replace("\\/", "/"))
    return {
        u
        for value in raw
        if (u := page_url(value))
        and (not partner_host(urlsplit(u).hostname) or campaign_type(row))
    }


def candidate_rows(cache, through):
    rows = {}
    for path in sorted((cache / "feeds").glob("*.json")):
        feed = read_json(path)
        if feed["region"] != "cn":
            continue
        for item in feed["rows"]:
            k = (feed["region"], feed["game"], item["postId"])
            row = {
                **item,
                "region": k[0],
                "gid": k[1],
                "article": article_url(k[0], k[1], k[2]),
                "category": feed["category"],
            }
            if k not in rows or item["structured"]:
                row["meta"] = row["meta"] or rows.get(k, {}).get("meta", {})
                rows[k] = row
            elif row["meta"]:
                rows[k]["meta"] = row["meta"]
    return rows


async def details(cache, rows):
    semi = asyncio.Semaphore(6)
    async with httpx.AsyncClient(
        timeout=15, headers={"User-Agent": "Mozilla/5.0", "x-rpc-language": "en-us"}
    ) as client:

        async def update(row):
            region, gid, pid = row["region"], row["gid"], row["postId"]
            if row["structured"]:
                return
            path = cache / "details" / f"{region}-{pid}.json"
            saved = read_json(path)
            if saved and "error" not in saved:
                row.update(saved)
                return
            host = (
                "https://bbs-api-os.hoyolab.com/community/post/wapi/"
                if region == "os"
                else "https://bbs-api.miyoushe.com/post/wapi/"
            )
            async with semi:
                try:
                    data = await public_json(
                        client,
                        host + "getPostFull",
                        {"gids": gid, "post_id": pid, "read": 1}
                        if region == "os"
                        else {"post_id": pid},
                        headers={
                            "Referer": "https://www.hoyolab.com/"
                            if region == "os"
                            else "https://www.miyoushe.com/"
                        },
                    )
                    p = data["post"]["post"]
                    if str(p["post_id"]) != pid:
                        raise ValueError("文章编号不匹配")
                    detail = {
                        "structured": p.get("structured_content") or "",
                        "snippet": p.get("content") or row["snippet"],
                        "cover": row["cover"]
                        or p.get("cover")
                        or next(iter(p.get("images") or []), ""),
                    }
                    row.update(detail)
                except (httpx.HTTPError, KeyError, ValueError) as e:
                    detail = {"error": str(e)}
                write_json(path, detail)

        await asyncio.gather(*(update(row) for row in rows.values()))


def build_list(cache, rows, through):
    year = through[:4]
    urls = {}
    versions = {}
    for row in sorted(
        rows.values(), key=lambda r: (r["date"], r["article"], str(r["postId"]))
    ):
        g = row["gid"]
        version = VERSION.search(row["title"])
        if version and RELEASE.search(row["title"]) and row["region"] == "cn":
            number = next(v for v in version.groups() if v)
            versions.setdefault(str(g), {}).setdefault(
                number, {"date": row["date"], "article": row["article"]}
            )
        end = (row.get("meta") or {}).get("end_at_sec")
        if (
            row["date"][:4] != year
            and not row.get("historicalWebActivity")
            and not (str(end).isdigit() and local_day(end) >= year + "-01-01")
        ):
            continue
        category = campaign_type(row)
        if not category and row.get("excerptOnly"):
            category = "来源摘要线索"
        links = set() if row.get("excerptOnly") else linked(row)
        for value in row.get("qrLinks", []):
            if resolved := page_url(value):
                links.add(resolved)
        if category and not links:
            key = f"{g}|announcement/{row['article']}"
            limited = (
                row.get("excerptOnly")
                or row.get("titleOnly")
                or not article_text(row).strip()
            )
            if (
                limited
                and key in urls
                and urls[key].get("noticeOnly") not in {"title", "excerpt"}
            ):
                continue
            urls[key] = {
                k: row[k]
                for k in ("gid", "region", "title", "date", "cover", "article")
            }
            app = bool(
                re.search(
                    r"小程序|支付宝|微信|美团.*(?:专属会场|打卡)",
                    article_text(row) + row["title"],
                )
            ) or any(
                v.startswith(("weixin:", "alipays:", "#小程序"))
                for v in row.get("qrLinks", [])
            )
            urls[key].update(
                key=key,
                url=row["article"],
                noticeOnly="title"
                if row.get("titleOnly")
                or not article_text(row).strip()
                and not row.get("excerptOnly")
                else "excerpt"
                if row.get("excerptOnly")
                else "appOnly"
                if app
                else "announcement",
                activityType=category,
                postersRead=row.get("postersRead", 0),
            )
        for url in sorted(links):
            key = f"{g}|" + identity(url)
            item = {
                k: row[k]
                for k in ("gid", "region", "title", "date", "cover", "article")
            }
            item.update(
                url=url,
                key=key,
                activityType=category,
                postersRead=row.get("postersRead", 0),
            )
            if urlsplit(url).hostname == "minas.mihoyo.com":
                codes = set(
                    re.findall(
                        r"(?:密码|提取码)[：:\s]+([A-Za-z0-9_-]+)", article_text(row)
                    )
                )
                if len(codes) == 1:
                    item["shareCode"] = codes.pop()
            if key not in urls or (
                HINT.search(row["title"]) and not HINT.search(urls[key]["title"])
            ):
                urls[key] = item
    for gid, url in PORTALS.items():
        key = f"{gid}|" + identity(url)
        urls.setdefault(
            key,
            dict(
                gid=gid,
                region="cn",
                title=PAGES[gid] + "官网",
                date="",
                cover="",
                article=url,
                url=url,
                key=key,
            ),
        )
    extra = [
        (2, "原神角色展示", "https://ys.mihoyo.com/main/character/mondstadt"),
        (1, "女武神展示", "https://www.bh3.com/valkyries"),
        (8, "代理人展示", "https://zzz.mihoyo.com/character"),
        (6, "角色展示", "https://sr.mihoyo.com/character"),
        (4, "未定事件簿主站", "https://wd.mihoyo.com/main"),
        (
            3,
            "HOUKAI CROSS",
            "https://webstatic.mihoyo.com/bh2/event/e20191116bengx5/index.html",
        ),
        (3, "联动专题", "https://www.benghuai.com/collaboration/"),
        (3, "装备与使魔资料", "https://www.benghuai.com/data/"),
        (2, "原神预约站", "https://ys.mihoyo.com/pre-register/"),
    ]
    for gid, title, url in extra:
        key = f"{gid}|" + identity(url)
        urls.setdefault(
            key,
            dict(
                gid=gid,
                region="cn",
                title=title,
                date="",
                cover="",
                article=url,
                url=url,
                key=key,
            ),
        )
    for child in read_json(cache / "gakuen/collaborations.json", []):
        if url := page_url(child["url"]):
            key = "3|" + identity(url)
            urls.setdefault(
                key,
                {
                    **child,
                    "key": key,
                    "url": url,
                    "gid": 3,
                    "region": "cn",
                    "cover": "",
                    "date": "",
                    "activityType": "联动 / 联名",
                },
            )
    for entry in read_json(ROOT / "scripts/importer/confirmed-entries.json", []):
        url = (
            page_url(entry["url"]) if not entry.get("noticeOnly") else entry["article"]
        )
        if url and entry["date"].startswith(year) and entry["date"] <= through:
            key = f"{entry['gid']}|" + identity(url)
            urls[key] = {**entry, "url": url, "key": key, "region": "cn", "cover": ""}
    by_game = {name: g for g, name in PAGES.items()}
    for ref in read_json(ROOT / "catalog.json")["projects"]:
        m = read_json(ROOT / ref["manifest"])
        g = by_game.get(m["game"])
        if g and m["eventDate"].startswith(year) and "-web-" not in m["id"]:
            key = f"{g}|" + identity(m["sourceUrl"])
            urls.setdefault(
                key,
                dict(
                    gid=g,
                    region="cn",
                    title=m["title"],
                    date=m["eventDate"],
                    cover=m["cover"]["url"],
                    article=(m.get("officialArticle") or {}).get("url", m["sourceUrl"]),
                    url=m["sourceUrl"],
                    key=key,
                ),
            )
    queue = {
        r["key"]: r for r in read_json(ROOT / "sync-state.json", {}).get("queue", [])
    }
    for failure in read_json(ROOT / "sync-failures.json", {}).get("items", []):
        post = queue.get(failure["key"], {})
        links = list(failure.get("links", []))
        if failure["key"] == "genshin.web_cn-157212":
            links.append(
                "https://act.mihoyo.com/ys/event/e20250620skk-fboy94/index.html"
            )
        for link in links:
            url = page_url(link)
            if url:
                key = "2|" + identity(url)
                row = urls.setdefault(
                    key,
                    dict(
                        gid=2,
                        region="cn",
                        title=failure["title"],
                        date=post.get("startTime", "")[:10],
                        cover=post.get("coverUrl", ""),
                        article="https://ys.mihoyo.com/main/news/detail/"
                        + failure["key"].split("-")[-1],
                        url=url,
                        key=key,
                    ),
                )
                row["previousFailure"] = True
    write_json(cache / "entries.json", list(urls.values()))
    write_json(cache / "versions.json", versions)
    return urls


async def main(args):
    cache = ROOT / ".cache" / f"annual-{args.through.year}"
    feeds = [("cn", g, c, None) for g in GAMES for c in (1, 2, 3)]
    feeds += [("cn", g, 0, uid) for g, uids in ACCOUNTS.items() for uid in uids]
    await harvest(cache, args.through.year, args.through.isoformat(), feeds)
    rows = candidate_rows(cache, args.through)
    if args.list_only:
        for row in rows.values():
            path = cache / "details" / f"{row['region']}-{row['postId']}.json"
            detail = read_json(path, {})
            if not row["structured"] and "error" not in detail:
                row.update(detail)
    else:
        await details(cache, rows)
    await supplement(cache, rows, args.through.isoformat(), reuse_errors=args.list_only)
    await gakuen_notices(cache, rows, args.through.isoformat())
    await posters(cache, rows, str(args.through.year))
    entries = build_list(cache, rows, args.through.isoformat())
    print(
        len(rows), "announcements;", len(entries), "distinct public entries", flush=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument("--list-only", action="store_true")
    asyncio.run(main(parser.parse_args()))
