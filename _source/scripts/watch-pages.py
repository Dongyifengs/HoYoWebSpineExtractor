"""Append immutable catalog snapshots when a domestic permanent page's Spine changes."""

import argparse
import asyncio
import hashlib
import importlib
import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from importer.year_sources import BEIJING, read_json, write_json

annual = importlib.import_module("publish-year")
sync = importlib.import_module("sync-news")
ROOT = annual.ROOT


def signature(items):
    groups = sorted(
        (
            i["skeleton"]["contentSha256"],
            i["atlas"]["contentSha256"],
            sorted((t["page"], t["contentSha256"]) for t in i["textures"]),
        )
        for i in items
    )
    return hashlib.sha256(
        json.dumps(groups, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def verify(items):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "scan.json"
        write_json(path, {"items": items})
        subprocess.run(
            ["node", "scripts/verify-resources.mjs", "--index", str(path)],
            cwd=ROOT,
            check=True,
            timeout=600,
        )


async def watch(day):
    pages = read_json(ROOT / "watch-pages.json")
    history = read_json(ROOT / "watch-history.json", {"pages": {}})
    catalog = read_json(ROOT / "catalog.json")
    if len({p["url"] for p in pages}) != len(pages):
        raise ValueError("白名单地址重复")
    semaphore = asyncio.Semaphore(2)

    async def inspect(page):
        url = page["url"]
        if (
            not annual.inv.page_url(url)
            or not url.startswith("https://")
            or urlsplit(url).query
        ):
            raise ValueError("白名单需要国服 HTTPS 常设页面：" + url)
        previous = history["pages"].get(url, [])
        async with semaphore:
            try:
                try:
                    items, audit = await asyncio.wait_for(
                        sync.extract(url, snapshot=True), 350
                    )
                except sync.EmptyActivity:
                    items, audit = [], {}
                fingerprint = signature(items)
                if (
                    not items
                    and not previous
                    or previous
                    and previous[-1]["signature"] == fingerprint
                ):
                    return None
                if items:
                    await asyncio.to_thread(verify, items)
                return page, items, audit, fingerprint
            except Exception as exc:
                print(
                    f"::warning::{page['title']} 核验失败，保留既有快照。{str(exc)[:160]}",
                    flush=True,
                )
                return False

    results = await asyncio.gather(*(inspect(page) for page in pages))
    changed = False
    for result in results:
        if not result:
            continue
        page, items, audit, fingerprint = result
        url = page["url"]
        log = history["pages"].setdefault(url, [])
        entry = {"date": day, "signature": fingerprint, "count": len(items)}
        if items:
            game = page["gameId"]
            page_key = hashlib.sha256(url.encode()).hexdigest()[:10]
            ident = f"snapshot-{page_key}-{len(log) + 1}-{fingerprint[:12]}"
            project = annual.project(
                dict(
                    gid=game,
                    title=page["title"],
                    article=url,
                    url=url,
                    region="cn",
                    date="",
                    cover="",
                ),
                {"items": items, "url": url, "audit": audit},
                ident,
                day,
            )
            project["title"] = f"{page['title']} · {day} 快照"
            project["snapshot"] = {"sequence": len(log) + 1, "signature": fingerprint}
            path = ROOT / "projects" / ident / "manifest.json"
            write_json(path, project)
            catalog["projects"].append(
                {
                    "id": ident,
                    "manifest": f"projects/{ident}/manifest.json",
                    "game": project["game"],
                    "title": project["title"],
                    "eventDate": day,
                    "gameVersion": "",
                    "versionBasis": "未标明",
                }
            )
            entry["projectId"] = ident
        log.append(entry)
        changed = True
    if changed:
        catalog["updatedAt"] = day
        # Older catalog records may not yet have been enriched by the annual import.
        if all("eventDate" in r and "title" in r for r in catalog["projects"]):
            catalog["projects"].sort(key=annual.archive_key)
        write_json(ROOT / "watch-history.json", history)
        write_json(ROOT / "catalog.json", catalog)
    errors = sum(v is False for v in results)
    print(
        f"白名单 {len(pages)} 页，变化 {sum(bool(v) for v in results)} 页，失败 {errors} 页。"
    )
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf8") as file:
            print(f"changed={str(changed).lower()}\nerrors={errors}", file=file)
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now(BEIJING).date().isoformat())
    asyncio.run(watch(parser.parse_args().date))
