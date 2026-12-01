"""Static recognition with resumable per-URL results. Never run downloaded JavaScript."""

import argparse
import asyncio
import hashlib
import importlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from importer.public_data import strip_private_parameters
from importer.shares import inspect_share
from importer.year_sources import read_json, write_json

inventory = importlib.import_module("audit-year")
sync = importlib.import_module("sync-news")


async def recognize(row):
    url = strip_private_parameters(row["url"])
    if urlsplit(url).hostname == "minas.mihoyo.com" and urlsplit(url).path.startswith(
        "/d/"
    ):
        return await inspect_share(url, row.get("shareCode"))
    if urlsplit(url).hostname in {"hoyo.link", "mhyurl.cn"}:
        async with httpx.AsyncClient(timeout=12) as client:
            for _ in range(6):
                response = await client.get(url, follow_redirects=False)
                if response.status_code >= 400:
                    response.raise_for_status()
                if not response.is_redirect:
                    break
                destination = urljoin(url, response.headers["location"])
                parsed = urlsplit(destination)
                if parsed.hostname == "webstatic.mihoyo.com" and parsed.path == "/short_link/404.html":
                    return {"status": "unresolved", "message": "官方短链已失效，活动原页待找回"}
                target = inventory.page_url(destination)
                if not target:
                    return {
                        "status": "external",
                        "externalHost": parsed.hostname,
                        "message": "跳转到站外或非素材页面",
                    }
                url = target
            if urlsplit(url).hostname in {"hoyo.link", "mhyurl.cn"}:
                return {"status": "unresolved", "message": "短链未返回可扫描的官方页面"}
    try:
        items, audit = await sync.extract(url, allow_partial=True)
        # The wish-box index and its detail view open the same game-specific prize pool.
        entry = urlsplit(url)
        if (entry.hostname == "webstatic.mihoyo.com"
                and entry.path.rstrip("/") in {"/bbs/event/mihoyo-coin", "/bbs/event/mihoyo-coin/index.html"}):
            biz = parse_qs(entry.query).get("biz")
            for page in audit.get("linkedPages", []):
                view = urlsplit(page)
                if (view.hostname == entry.hostname and view.path == "/bbs/event/mihoyo-coin/detail.html"
                        and biz and parse_qs(view.query).get("biz") == biz):
                    url = page
                    break
        return {"status": "detected", "url": url, "items": items, "audit": audit}
    except sync.EmptyActivity as e:
        return {"status": "empty", "url": url, "message": str(e)}
    except sync.AssetValidationError as e:
        return {
            "status": "unmatched",
            "url": url,
            "message": str(e)[:320],
            "skeletons": e.evidence.get("skeletonCount", 0),
        }


def scan(row, path, attempt):
    try:
        data = asyncio.run(
            asyncio.wait_for(recognize(row), timeout=170 if attempt == 1 else 230)
        )
    except Exception as exc:
        data = {"status": "unresolved", "message": str(exc)[:250] or type(exc).__name__}
    if attempt > 1:
        previous = read_json(path, {})
        if len(previous.get("items", [])) > len(data.get("items", [])):
            data = previous
    data["attempts"] = attempt
    if urlsplit(row["url"]).hostname == "minas.mihoyo.com":
        data["shareChecked"] = True
    write_json(path, data)
    return data["status"]


def result_path(cache, row):
    return cache / "scans" / (hashlib.sha256(row["key"].encode()).hexdigest() + ".json")


def main(args):
    cache = inventory.ROOT / ".cache" / f"annual-{args.year}"
    rows = read_json(cache / "entries.json", [])
    catalog = read_json(inventory.ROOT / "catalog.json")
    known = {
        inventory.identity(read_json(inventory.ROOT / r["manifest"])["sourceUrl"])
        for r in catalog["projects"]
    }
    with ProcessPoolExecutor(args.workers) as pool:
        futures = {}
        for r in sorted(
            rows,
            key=lambda r: (
                not ("/event/" in r["url"] or "/puzzle/" in r["url"]),
                r["date"],
            ),
            reverse=False,
        ):
            if r.get("noticeOnly") or not inventory.page_url(r["url"]):
                continue
            if args.dated_only and r["date"][:4] != str(args.year):
                continue
            path = result_path(cache, r)
            data = read_json(path, {})
            partial = bool(data.get("audit", {}).get("issues"))
            external = data.get("status") == "external" and not data.get("externalHost")
            if inventory.identity(r["url"]) in known and not (
                r.get("previousFailure") or partial
            ):
                continue
            upgrade_share = (
                args.retry
                and urlsplit(r["url"]).hostname == "minas.mihoyo.com"
                and not data.get("shareChecked")
            )
            recheck = args.recheck_pages and r["date"][:4] == str(args.year) and (
                data.get("status") in {"empty", "unmatched", "unresolved"} or partial
            )
            if (
                data
                and not recheck
                and not upgrade_share
                and (
                    not args.retry
                    or (
                        data["status"] not in {"empty", "unresolved", "unmatched"}
                        and not partial
                        and not external
                    )
                    or data["attempts"] >= 2
                )
            ):
                continue
            futures[pool.submit(scan, r, path, data.get("attempts", 0) + 1)] = r
        print("Queued", len(futures), flush=True)
        for i, future in enumerate(as_completed(futures), 1):
            print(
                i,
                len(futures),
                future.result(),
                strip_private_parameters(futures[future]["key"])[:115],
                flush=True,
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--retry", action="store_true")
    p.add_argument("--dated-only", action="store_true", help="只处理归属于该年的入口")
    p.add_argument("--recheck-pages", action="store_true", help="使用当前识别器重查当年未完整识别的活动入口")
    main(p.parse_args())
