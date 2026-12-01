"""Publish verified Spine groups and the audit status of every inspected entry."""

import argparse
import hashlib
import html
import importlib
import re
from collections import Counter
from datetime import date
from pathlib import Path

from importer.year_sources import read_json, write_json

inv = importlib.import_module("audit-year")
scan = importlib.import_module("scan-year")
ROOT = inv.ROOT


def version_for(gid, title, day, versions, article):
    match = inv.VERSION.search(title)
    if match:
        return {
            "gameVersion": next(g for g in match.groups() if g),
            "versionBasis": "公告标注",
            "versionSource": article,
        }
    if not day or gid in (9, 10, 11):
        return {"gameVersion": "", "versionBasis": "未标明"}
    timeline = [
        (v["date"], k, v["article"])
        for k, v in versions.get(str(gid), {}).items()
        if v["date"] <= day
    ]
    if not timeline:
        return {"gameVersion": "", "versionBasis": "未标明"}
    _, number, url = max(timeline)
    return {
        "gameVersion": number,
        "versionBasis": "按同期版本公告归类",
        "versionSource": url,
    }


def project(row, data, ident, through):
    items = data["items"]
    directory = ROOT / "projects" / ident
    directory.mkdir(exist_ok=True)
    url = data.get("url", row["url"])
    game = inv.PAGES[row["gid"]]
    cover_url = row["cover"] or next(
        (
            texture["url"]
            for item in items
            for texture in item["textures"]
            if not texture.get("key")
        ),
        None,
    )
    if not cover_url:
        cover_url = "https://spine.moyijiangnan.cn/favicon.svg"
    cover = {
        "url": cover_url,
        "alt": row["title"],
        "sourceUrl": row["article"],
        "kind": "official-news-cover" if row["cover"] else "preview",
    }
    portal = inv.identity(url) in {inv.identity(p) for p in inv.PORTALS.values()}
    permanent = portal or not row["date"]
    title = game + "官网" if portal else row["title"]
    cover["alt"] = title
    m = {
        "schemaVersion": 1,
        "id": ident,
        "title": title,
        "subtitle": game + " · 国服",
        "game": game,
        "kind": "常设网页" if permanent else row.get("activityType") or "官方网页",
        "eventDate": through if permanent else row["date"],
        "indexedAt": through,
        "sizeMeasuredOn": through,
        "sourceUrl": url,
        "cover": cover,
        "spineIndex": "spine/index.json",
        "spineCount": len(items),
        "textureCount": sum(len(i["textures"]) for i in items),
        "tags": [game, "官方网页"],
        "officialArticle": {
            "url": row["article"],
            "title": row["title"],
            "publishedAt": row["date"],
            "source": row["article"],
        },
        "activityPeriod": "公告发布于 " + row["date"]
        if not permanent
        else "常设页面，核验于 " + through,
        "activitySummary": data.get("audit", {}).get("pageTitle") or title,
        "importAudit": data["audit"],
    }
    write_json(directory / "manifest.json", m)
    write_json(directory / "cover.json", cover)
    write_json(
        directory / "spine/index.json",
        {"schemaVersion": 1, "projectId": ident, "items": items},
    )
    template = (ROOT / "projects/nicoles-tea-party/index.html").read_text("utf8")
    template = template.replace(
        'data-project="nicoles-tea-party"', f'data-project="{ident}"'
    )
    (directory / "index.html").write_bytes(
        re.sub(
            r"<title>.*?</title>",
            lambda _: "<title>" + html.escape(title) + " · Spine 素材工作台</title>",
            template,
        ).encode()
    )
    return m


def group_signature(gid, url, items):
    def resource(ref):
        return (ref.get("url", ""), ref.get("key", "")) if ref else ("", "")

    return (
        gid,
        inv.identity(url),
        tuple(
            sorted(
                (
                    resource(i.get("skeleton")),
                    resource(i.get("atlas")),
                    tuple(resource(t) for t in i["textures"]),
                )
                for i in items
            )
        ),
    )


def archive_key(ref):
    version = ref.get("gameVersion", "")
    if version.startswith("月之") and version[-1] in "一二三四五六七八":
        major, minor = 6, "一二三四五六七八".index(version[-1])
    elif re.fullmatch(r"\d+\.\d+", version):
        major, minor = map(int, version.split("."))
    else:
        major, minor = -1, -1
    day = ref["eventDate"].replace("-", "")
    return (ref["game"], -int(day[:4]), -major, -minor, -int(day), ref["title"])


def publish(through, checked_on=None, supplements=()):
    year = int(through[:4])
    checked_on = checked_on or date.today().isoformat()
    cache = ROOT / ".cache" / f"annual-{through[:4]}"
    catalog = read_json(ROOT / "catalog.json")
    versions = read_json(cache / "versions.json")
    manifests = {r["id"]: read_json(ROOT / r["manifest"]) for r in catalog["projects"]}
    known = {inv.identity(m["sourceUrl"]): k for k, m in manifests.items()}
    for url, snapshots in read_json(ROOT / "watch-history.json", {"pages": {}})[
        "pages"
    ].items():
        available = [
            r["projectId"] for r in snapshots if r.get("projectId") in manifests
        ]
        if available:
            known[inv.identity(url)] = available[-1]
    source_groups = {}
    permanent_urls = {
        inv.identity(p["url"]) for p in read_json(ROOT / "watch-pages.json", [])
    }
    events = []
    game_ids = {v: k for k, v in inv.PAGES.items()}
    for ident, m in manifests.items():
        index = read_json(ROOT / "projects" / ident / m["spineIndex"])
        source_groups[
            group_signature(game_ids.get(m["game"]), m["sourceUrl"], index["items"])
        ] = ident
    candidates = {}
    for directory in (cache, *supplements):
        rows = read_json(directory / "entries.json", [])
        rows += read_json(directory / "supplemental-notices.json", [])
        for row in rows:
            if row.get("region") != "cn" or (
                row["date"] and row["date"][:4] != through[:4]
            ):
                continue
            if not row["date"] and checked_on[:4] != through[:4]:
                continue
            path = scan.result_path(directory, row)
            data = read_json(path, {})
            proof = read_json(directory / "verified" / path.name, {})
            verified = bool(
                data.get("items")
                and proof.get("accepted")
                and proof.get("signature")
                == hashlib.sha256(path.read_bytes()).hexdigest()
            )
            rank = (
                verified,
                proof.get("accepted", 0) if verified else 0,
                bool(data),
                bool(row.get("evidence")),
            )
            key = (
                (row["gid"], row["article"], "notice")
                if row.get("noticeOnly")
                else row["key"]
            )
            if key not in candidates or rank > candidates[key][0]:
                candidates[key] = (rank, row, data, proof)
    for rank, row, data, proof in candidates.values():
        url = data.get("url", row["url"])
        identity = inv.identity(url)
        status = row.get("noticeOnly") or data.get("status", "pending")
        ident = known.get(identity)
        if ident and manifests[ident]["game"] != inv.PAGES[row["gid"]]:
            ident = None
        retired = (
            row["url"].startswith("https://mhyurl.cn/")
            and url != row["url"]
            and (identity in permanent_urls or identity == "https://ys.mihoyo.com")
        )
        if retired:
            status, ident = "unresolved", None
        if status == "detected" and (
            not ident or ("-web-" in ident and identity not in permanent_urls)
        ):
            slug = inv.GAMES[row["gid"]][0] if row["gid"] in inv.GAMES else "nodusfall"
            new_id = slug + "-web-" + hashlib.sha256(identity.encode()).hexdigest()[:12]
            verified = rank[0]
            rejected = set(proof.get("rejected", []))
            items = [
                item
                for item in data["items"]
                if verified and item["id"] not in rejected
            ]
            if items:
                signature = group_signature(row["gid"], url, items)
                ident = source_groups.get(signature) or ident or new_id
                update = ident not in manifests
                if (
                    not update
                    and ident == new_id
                    and signature not in source_groups
                    and manifests[ident]["eventDate"] == row["date"]
                ):
                    old_items = read_json(
                        ROOT / "projects" / ident / manifests[ident]["spineIndex"]
                    )["items"]
                    update = {i["id"] for i in old_items} <= {i["id"] for i in items}
                if update:
                    m = project(row, {**data, "items": items}, ident, checked_on)
                    if ident not in manifests:
                        catalog["projects"].append(
                            {"id": ident, "manifest": f"projects/{ident}/manifest.json"}
                        )
                    manifests[ident] = m
                source_groups[signature] = ident
                known[identity] = ident
            else:
                status = "unmatched"
        event = {
            "game": inv.PAGES[row["gid"]],
            "date": row["date"],
            "title": row["title"],
            "region": row["region"],
            "url": url,
            "article": row["article"],
            "status": "indexed" if ident else status,
            "attempts": data.get("attempts", 0),
            "activityType": row.get("activityType") or "其他公开入口",
            "postersRead": row.get("postersRead", 0),
            **version_for(
                row["gid"], row["title"], row["date"], versions, row["article"]
            ),
        }
        if status == "detected" and not ident:
            event["status"] = "unmatched"
        if ident:
            event["projectId"] = ident
        if data.get("audit", {}).get("issues"):
            event["partial"] = True
        if row.get("evidence"):
            event["note"] = row["evidence"][:270]
        if data.get("message"):
            event["note"] = data["message"][:270]
        if retired:
            event.update(
                status="unresolved",
                url=row["url"],
                note="原短链现跳转至常设页面，未能从该短链核实原活动。",
            )
            event.pop("projectId", None)
        if data.get("skeletons"):
            event["skeletons"] = data["skeletons"]
        if row.get("previousFailure"):
            event["previousFailure"] = True
        events.append(event)
    for ref in catalog["projects"]:
        m = manifests[ref["id"]]
        ref.update({key: m[key] for key in ("title", "game", "eventDate")})
        if not m["eventDate"].startswith(through[:4]):
            continue
        info = version_for(
            game_ids.get(m["game"]),
            m["title"] + " " + m.get("subtitle", ""),
            "" if m.get("kind") == "常设网页" else m["eventDate"],
            versions,
            (m.get("officialArticle") or {}).get("url", m["sourceUrl"]),
        )
        ref.update(info)
    feeds = [read_json(p) for p in sorted((cache / "feeds").glob("cn-*.json"))]
    checked = {
        (r["region"], r["game"], p["postId"])
        for r in feeds
        for p in r["rows"]
        if p["date"][:4] == through[:4]
    }
    counts = Counter(e["status"] for e in events)
    channel_coverage = read_json(
        cache / "hoyonews/coverage.json", {"byGame": {}, "unread": []}
    )
    channels = read_json(cache / "hoyonews/channels.json", {})
    publisher_stats = []
    for gid, game in inv.PAGES.items():
        primary = {
            (f["region"], p["postId"])
            for f in feeds
            if f["game"] == gid
            for p in f["rows"]
            if p["date"][:4] == through[:4]
        }
        stats = channel_coverage["byGame"].get(str(gid), {})
        publisher_stats.append(
            {
                "game": game,
                "community": len(primary),
                "listed": stats.get("listed", 0),
                "unread": stats.get("unread", 0),
                "channels": sum(v["gameId"] == gid for v in channels.values()),
                "projects": sum(
                    m["game"] == game and m["eventDate"][:4] == through[:4]
                    for m in manifests.values()
                ),
            }
        )
    folder = ROOT / "public"
    gaps_path = folder / (
        "annual-source-gaps.json" if year == 2026 else f"history/{year}-gaps.json"
    )
    write_json(gaps_path, channel_coverage["unread"])
    report = {
        "year": year,
        "checkedOn": checked_on,
        "through": through,
        "announcements": len(checked),
        "games": list(inv.PAGES.values()),
        "counts": dict(counts),
        "posters": sum(
            "links" in read_json(p) for p in (cache / "posters").glob("*.json")
        ),
        "region": "cn",
        "hoyoNews": {
            "channels": len(channels),
            "channelDates": dict(sorted(channels.items())),
            "coverage": publisher_stats,
            "unread": len(channel_coverage["unread"]),
            "search": channel_coverage.get("search", {}),
            "gakuenNotices": read_json(cache / "gakuen/coverage.json", {}).get(
                "read", 0
            ),
        },
        "feeds": [
            {
                "game": inv.PAGES[f["game"]],
                "region": f["region"],
                "pages": f["pages"],
                "complete": f["complete"],
            }
            for f in feeds
        ],
        "detailFailures": sum(
            "error" in read_json(p) for p in (cache / "details").glob("cn-*.json")
        ),
        "events": events,
    }
    write_json(
        folder / ("annual-audit.json" if year == 2026 else f"history/{year}.json"),
        report,
    )
    catalog["auditYears"] = sorted(
        {*catalog.get("auditYears", [2026]), year}, reverse=True
    )
    catalog["updatedAt"] = max(catalog.get("updatedAt", ""), checked_on)
    catalog["projects"].sort(key=archive_key)
    write_json(ROOT / "catalog.json", catalog)
    print(len(catalog["projects"]), counts)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--through", required=True)
    p.add_argument("--checked-on", default=date.today().isoformat())
    p.add_argument("--supplement", type=Path, action="append", default=[])
    args = p.parse_args()
    publish(args.through, args.checked_on, args.supplement)
