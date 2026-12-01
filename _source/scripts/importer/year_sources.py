"""Read the official CN and international news directories without loading event scripts."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx

BEIJING = timezone(timedelta(hours=8))
GAMES = {
    2: ("genshin", "原神", "ys"),
    6: ("hsr", "崩坏：星穹铁道", "sr"),
    8: ("zzz", "绝区零", "zzz"),
    1: ("bh3", "崩坏3", "bh3"),
    3: ("bh2", "崩坏学园2", "bh2"),
    4: ("tot", "未定事件簿", "wd"),
    10: ("planet", "星布谷地", "planet"),
    9: ("hna", "崩坏：因缘精灵", "hna"),
}
LISTS = {
    "cn": "https://bbs-api.miyoushe.com/painter/wapi/getNewsList",
    "os": "https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList",
}
ACCOUNTS = "https://bbs-api.miyoushe.com/post/wapi/userPost"


def write_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    tmp.replace(path)


def read_json(path, fallback=None):
    return json.loads(path.read_text("utf8")) if path.is_file() else fallback


def local_day(stamp):
    return datetime.fromtimestamp(int(stamp), BEIJING).date().isoformat()


async def public_json(client, url, params, headers=None):
    for tries in range(3):
        try:
            response = await client.get(url, params=params, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if payload.get("retcode") != 0:
                raise ValueError(
                    f"接口返回 {payload.get('retcode')}：{payload.get('message') or '无错误说明'}"
                )
            return payload["data"]
        except (httpx.HTTPError, ValueError) as error:
            if (
                tries == 2
                or isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code in (401, 403, 404)
            ):
                raise
            await asyncio.sleep(tries + 1)


def article_url(region, gid, post_id):
    if region == "os":
        return "https://www.hoyolab.com/article/" + post_id
    return f"https://www.miyoushe.com/{GAMES[gid][2]}/article/{post_id}"


def compact(entry):
    p = entry.get("post") or {}
    stamp = p.get("created_at")
    if not stamp or not p.get("subject") or not p.get("post_id"):
        return None
    cover = (
        p.get("cover")
        or (entry.get("cover") or {}).get("url")
        or next(iter(p.get("images") or []), "")
    )
    return {
        "postId": str(p["post_id"]),
        "title": p["subject"],
        "date": local_day(stamp),
        "uid": str(p.get("uid") or ""),
        "cover": cover,
        "snippet": p.get("content") or "",
        "structured": p.get("structured_content") or "",
        "meta": entry.get("news_meta") or {},
        "link": p.get("link") or (entry.get("news_meta") or {}).get("link") or "",
    }


async def collect_feed(client, region, gid, category, year, through, dest, uid=None):
    articles = {}
    cursor = ""
    seen = set()
    start = f"{year}-01-01"
    # The previous quarter supplies ongoing events which overlapped January and release dates.
    lower = (date(year, 1, 1) - timedelta(days=65)).isoformat()
    pages = 0
    complete = False
    error = ""
    while cursor not in seen:
        seen.add(cursor)
        params = (
            {"uid": uid, "size": 50, "offset": cursor}
            if uid
            else {
                "gids": gid,
                "type": category,
                "page_size": 50,
                "last_id": cursor or "0",
            }
        )
        try:
            data = await public_json(client, ACCOUNTS if uid else LISTS[region], params)
            if not isinstance(data.get("list"), list):
                raise ValueError("缺少文章列表")
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            error = str(exc)
            break
        pages += 1
        dates = []
        for entry in data["list"]:
            row = compact(entry)
            if not row or (uid and row["uid"] != str(uid)):
                continue
            dates.append(row["date"])
            if uid and str(entry["post"].get("game_id") or gid) != str(gid):
                continue
            if lower <= row["date"] <= through:
                articles[row["postId"]] = row
        if data.get("is_last") or not data["list"] or (dates and max(dates) < lower):
            complete = True
            break
        cursor = str(data.get("next_offset" if uid else "last_id") or "")
        if not cursor:
            break
    result = {
        "game": gid,
        "region": region,
        "category": category,
        "uid": uid,
        "pages": pages,
        "start": start,
        "through": through,
        "complete": complete,
        "error": error,
        "rows": list(articles.values()),
    }
    write_json(dest, result)
    print(
        dest.stem,
        pages,
        len(articles),
        "OK" if complete else error or "分页中断",
        flush=True,
    )
    return result


async def harvest(cache, year, through, feeds):
    semaphore = asyncio.Semaphore(5)
    async with httpx.AsyncClient(
        timeout=22, headers={"User-Agent": "Mozilla/5.0", "x-rpc-language": "en-us"}
    ) as client:

        async def fetch(feed):
            region, gid, category, uid = feed
            dest = cache / "feeds" / f"{region}-{gid}-{uid or category}.json"
            saved = read_json(dest, {})
            if saved.get("complete") and saved.get("through") == through:
                return
            async with semaphore:
                await collect_feed(
                    client, region, gid, category, year, through, dest, uid
                )

        await asyncio.gather(*(fetch(feed) for feed in feeds))
