"""Publish verified Spine groups and the audit status of every inspected entry."""

import argparse
import hashlib
import html
import importlib
import re
from collections import Counter
from copy import deepcopy
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from importer.public_data import public_data, strip_private_parameters
from importer.year_sources import read_json, write_json as save_json

inv = importlib.import_module("audit-year")
scan = importlib.import_module("scan-year")
ROOT = inv.ROOT


def write_json(path, data):
    save_json(path, public_data(data))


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
    title = strip_private_parameters(game + "官网" if portal else row["title"])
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
    if row.get("edition"):
        m["activityPeriod"] += "。各期共用此入口，当前可播放资源核验于 " + through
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


def recurring_editions(records):
    dates = {}
    for record in records:
        key = (record["gid"], inv.identity(record["url"]))
        dates.setdefault(key, set()).add(record["date"])
    return {key: days for key, days in dates.items() if len(days) > 1}


def edition_for(editions, gid, url, day):
    return day if day in editions.get((gid, inv.identity(url)), ()) else ""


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


def apply_snapshot_attributions(catalog, records):
    aliases = {r["id"]: {k: v for k, v in r.items() if k != "id"} for r in records}
    published = {r["id"] for r in catalog["projects"]}
    missing = {r["snapshotId"] for r in records} - published
    if missing:
        raise ValueError(f"归属更正的目标快照不在目录中：{sorted(missing)}")
    catalog["projectAliases"] = aliases
    catalog["projects"] = [r for r in catalog["projects"] if r["id"] not in aliases]
    return {inv.identity(r["url"]): r for r in records}


def snapshot_assets(items):
    def resource(ref):
        return tuple(ref.get(key) for key in ("url", "key", "format", "sourceSha256", "sizeBytes"))

    return Counter(
        (resource(item["skeleton"]), resource(item["atlas"]),
         tuple((texture["page"], resource(texture))
               for texture in sorted(item["textures"], key=lambda ref: ref["page"])))
        for item in items
    )


def correct_snapshot_event(event, aliases, sources, manifests):
    ident = event.get("projectId")
    correction = aliases.get(ident)
    matched = sources.get(inv.identity(event["url"]))
    if not correction and matched and event["status"] == "snapshotOnly":
        correction = matched
    target = correction["snapshotId"] if correction else event.get("snapshotId")
    if not target and ident in manifests and manifests[ident].get("snapshot"):
        source = inv.identity(manifests[ident]["sourceUrl"])
        if (event["date"] and inv.identity(event["url"]) == source
                and inv.identity(event["article"]) != source):
            target = ident
    if not target:
        return
    snapshot = manifests[target]
    event.pop("projectId", None)
    event.pop("partial", None)
    event.update(
        status="snapshotOnly", snapshotId=target, snapshotUrl=snapshot["sourceUrl"],
        note=f"核验时识别到的素材来自{snapshot['eventDate']}的常设页快照。原活动素材仍待找回。",
    )
    if correction and correction["article"] == event["article"] and correction.get("relatedProjectId") in manifests:
        for key in ("relatedProjectId", "relatedLabel", "note"):
            event[key] = correction[key]


def verified_wishbox_views(seeds):
    views = {}
    for seed in seeds:
        index = seed.get("wishboxIndex")
        if not index:
            continue
        detail = seed["url"]
        biz = parse_qs(urlsplit(index).query).get("biz", [])
        folder = "https://webstatic.mihoyo.com/bbs/event/mihoyo-coin"
        if (len(biz) != 1 or inv.identity(index) != folder + "?biz=" + biz[0]
                or inv.identity(detail) != folder + "/detail.html?biz=" + biz[0]):
            continue
        for url in (index, detail):
            key = (inv.PAGES[seed["gid"]], seed["date"], seed["article"], inv.identity(url))
            views[key] = seed
    return views


def merge_wishbox_events(events, views):
    groups = {}
    for event in events:
        key = (event.get("game"), event.get("date"), event.get("article"), inv.identity(event["url"]))
        seed = views.get(key)
        if seed:
            groups.setdefault((*key[:3], inv.identity(seed["url"])), []).append(event)
    duplicates = set()
    for key, rows in groups.items():
        seed = views[key]
        index, detail = seed["wishboxIndex"], seed["url"]
        by_project = {}
        for row in rows:
            if row["status"] == "indexed" and row.get("projectId"):
                by_project.setdefault(row["projectId"], []).append(row)
        for matches in by_project.values():
            kept = matches[0]
            kept.update(url=detail, entryUrl=index)
            if seed.get("occurrences"):
                kept["occurrences"] = seed["occurrences"]
            kept["attempts"] = max(r.get("attempts", 0) for r in matches)
            kept["postersRead"] = max(r.get("postersRead", 0) for r in matches)
            duplicates.update(id(r) for r in matches[1:])
        if len(by_project) == 1:
            # Older reports may still label the very same notice's index as unmatched.
            duplicates.update(id(r) for r in rows if r["status"] == "unmatched"
                              and not r.get("projectId") and inv.identity(r["url"]) == inv.identity(index))
    return [row for row in events if id(row) not in duplicates]


def update_snapshot_report(report, catalog, sources, manifests, wishbox_views=None):
    for event in report["events"]:
        correct_snapshot_event(event, catalog["projectAliases"], sources, manifests)
    indexed = {e["projectId"]: e for e in report["events"] if e.get("status") == "indexed" and e.get("projectId")}
    year = str(report["year"])
    through = report.get("through", year + "-12-31")
    for ident, manifest in manifests.items():
        day = manifest["eventDate"]
        if not manifest.get("snapshot") or day[:4] != year or day > through:
            continue
        event = indexed.get(ident)
        if event is None:
            event = {"projectId": ident, "status": "indexed", "attempts": 0, "postersRead": 0}
            report["events"].append(event)
        event.update(game=manifest["game"], date=day, title=manifest["title"], region="cn",
                     url=manifest["sourceUrl"], article=manifest["sourceUrl"],
                     activityType="常设页快照", gameVersion="", versionBasis="未标明")
        event.pop("versionSource", None)
    if wishbox_views:
        report["events"] = merge_wishbox_events(report["events"], wishbox_views)
    report["counts"] = dict(Counter(e["status"] for e in report["events"]))
    projects = Counter(m["game"] for m in manifests.values()
                       if m["eventDate"][:4] == str(report["year"]))
    for row in report.get("hoyoNews", {}).get("coverage", []):
        row["projects"] = projects[row["game"]]
    cleaned = public_data(report)
    report.clear()
    report.update(cleaned)


def apply_display_source(manifest, seed):
    directory = ROOT / "projects" / manifest["id"]
    cover = {**manifest["cover"], "alt": seed["title"]}
    article = {"url": seed["article"], "title": seed["title"],
               "publishedAt": seed["date"], "source": seed["article"]}
    fields = {"title": seed["title"], "kind": seed["activityType"], "sourceUrl": seed["url"],
              "officialArticle": article, "cover": cover, **seed["display"]}
    if any(manifest.get(key) != value for key, value in fields.items()):
        manifest.update(fields)
        write_json(directory / "manifest.json", manifest)
    if read_json(directory / "cover.json", {}) != cover:
        write_json(directory / "cover.json", cover)
    page = directory / "index.html"
    title = "<title>" + html.escape(seed["title"]) + " · Spine 素材工作台</title>"
    previous = page.read_text("utf8")
    updated = re.sub(r"<title>.*?</title>", lambda _: title, previous, count=1)
    if updated != previous:
        page.write_bytes(updated.encode())


def label_display_event(event, seed):
    if event["article"] != seed["article"]:
        event["referringArticle"] = event["article"]
    event.update(title=seed["title"], article=seed["article"], activityType=seed["activityType"])


def publish(through, checked_on=None, supplements=()):
    year = int(through[:4])
    checked_on = checked_on or date.today().isoformat()
    cache = ROOT / ".cache" / f"annual-{through[:4]}"
    catalog = read_json(ROOT / "catalog.json")
    sources = apply_snapshot_attributions(
        catalog, read_json(ROOT / "scripts/importer/snapshot-attributions.json")
    )
    versions = read_json(cache / "versions.json")
    manifests = {r["id"]: read_json(ROOT / r["manifest"]) for r in catalog["projects"]}
    game_ids = {v: k for k, v in inv.PAGES.items()}
    seeds = public_data(read_json(ROOT / "scripts/importer/confirmed-entries.json", []))
    editions = recurring_editions(seeds)
    display_sources = {(r["gid"], inv.identity(r["url"]), r["date"]): r
                       for r in seeds if r.get("display") and not r.get("noticeOnly")}
    known = {}
    for ident, manifest in manifests.items():
        gid = game_ids.get(manifest["game"])
        url = manifest["sourceUrl"]
        edition = edition_for(editions, gid, url, manifest["eventDate"])
        known[(gid, inv.identity(url), edition)] = ident
    for url, snapshots in read_json(ROOT / "watch-history.json", {"pages": {}})[
        "pages"
    ].items():
        available = [
            r["projectId"] for r in snapshots if r.get("projectId") in manifests
        ]
        if available:
            ident = available[-1]
            known[(game_ids.get(manifests[ident]["game"]), inv.identity(url), "")] = ident
    source_groups = {}
    snapshot_groups = {}
    permanent_urls = {
        inv.identity(p["url"]) for p in read_json(ROOT / "watch-pages.json", [])
    }
    events = []
    for ident, m in manifests.items():
        index = read_json(ROOT / "projects" / ident / m["spineIndex"])
        if m.get("snapshot"):
            snapshot_groups[ident] = snapshot_assets(index["items"])
        gid = game_ids.get(m["game"])
        edition = edition_for(editions, gid, m["sourceUrl"], m["eventDate"])
        source_groups[(group_signature(gid, m["sourceUrl"], index["items"]), edition)] = ident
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
        edition = edition_for(editions, row["gid"], url, row["date"])
        project_key = (row["gid"], identity, edition)
        ident = known.get(project_key)
        confirmed_snapshot = sources.get(identity) or sources.get(inv.identity(row["url"]))
        if confirmed_snapshot:
            if data.get("status") == "detected" and rank[0]:
                if (proof.get("rejected") or proof["accepted"] != len(data["items"])
                        or snapshot_assets(data["items"]) != snapshot_groups[confirmed_snapshot["snapshotId"]]):
                    confirmed_snapshot = None
            elif row["article"] != confirmed_snapshot["article"]:
                confirmed_snapshot = None
        retired = (
            row["url"].startswith("https://mhyurl.cn/")
            and url != row["url"]
            and (identity in permanent_urls or identity == "https://ys.mihoyo.com")
        )
        if confirmed_snapshot:
            status, ident = "snapshotOnly", confirmed_snapshot["snapshotId"]
        elif retired:
            status, ident = "unresolved", None
        if status == "detected" and (
            not ident or ("-web-" in ident and identity not in permanent_urls)
        ):
            slug = inv.GAMES[row["gid"]][0] if row["gid"] in inv.GAMES else "nodusfall"
            project_source = identity + ("|" + edition if edition else "")
            new_id = slug + "-web-" + hashlib.sha256(project_source.encode()).hexdigest()[:12]
            if new_id in catalog["projectAliases"]:
                project_source += "|" + row["date"]
                new_id = slug + "-web-" + hashlib.sha256(project_source.encode()).hexdigest()[:12]
            verified = rank[0]
            rejected = set(proof.get("rejected", []))
            items = [
                item
                for item in data["items"]
                if verified and item["id"] not in rejected
            ]
            if items:
                signature = (group_signature(row["gid"], url, items), edition)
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
                    m = project({**row, "edition": edition}, {**data, "items": items}, ident, checked_on)
                    if ident not in manifests:
                        catalog["projects"].append(
                            {"id": ident, "manifest": f"projects/{ident}/manifest.json"}
                        )
                    manifests[ident] = m
                source_groups[signature] = ident
                known[project_key] = ident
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
            if event["status"] == "indexed" and not confirmed_snapshot:
                seed = display_sources.get((row["gid"], identity, row["date"]))
                if seed:
                    label_display_event(event, seed)
        if data.get("audit", {}).get("issues"):
            event["partial"] = True
        if row.get("evidence"):
            event["note"] = row["evidence"][:270]
        elif data.get("message"):
            event["note"] = data["message"][:270]
        if confirmed_snapshot:
            event["url"] = row["url"]
            event["status"] = "snapshotOnly"
            event["snapshotId"] = confirmed_snapshot["snapshotId"]
        elif retired:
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
        seed = display_sources.get((game_ids.get(m["game"]), inv.identity(m["sourceUrl"]), m["eventDate"]))
        if seed and m["eventDate"].startswith(through[:4]):
            apply_display_source(m, seed)
            for key in ("kind", "cover"):
                if key in ref:
                    ref[key] = m[key]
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
    wishbox_views = verified_wishbox_views(seeds)
    update_snapshot_report(report, catalog, sources, manifests, wishbox_views)
    current_path = folder / ("annual-audit.json" if year == 2026 else f"history/{year}.json")
    for prior_path in (folder / "annual-audit.json", *sorted((folder / "history").glob("????.json"))):
        if prior_path == current_path or not prior_path.exists():
            continue
        previous = read_json(prior_path)
        before = deepcopy(previous)
        update_snapshot_report(previous, catalog, sources, manifests, wishbox_views)
        if before != previous:
            write_json(prior_path, previous)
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
    print(len(catalog["projects"]), report["counts"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--through", required=True)
    p.add_argument("--checked-on", default=date.today().isoformat())
    p.add_argument("--supplement", type=Path, action="append", default=[])
    args = p.parse_args()
    publish(args.through, args.checked_on, args.supplement)
