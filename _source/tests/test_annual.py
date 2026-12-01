import importlib
import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
inventory = importlib.import_module("audit-year")
scanner = importlib.import_module("scan-year")
publisher = importlib.import_module("publish-year")


class AnnualTests(unittest.IsolatedAsyncioTestCase):
    def test_each_verified_snapshot_is_listed_once_by_verification_date(self):
        url = "https://yyjl.mihoyo.com/"
        observed = {"game": "因缘精灵", "snapshot": {"sequence": 1}, "eventDate": "2026-11-30",
                    "title": "官网快照", "sourceUrl": url}
        manifests = {"snapshot-1": observed, "snapshot-2": {**observed, "sourceUrl": url + "roles"},
                     "future": {**observed, "eventDate": "2026-12-15"}, "older": {**observed, "eventDate": "2025-05-05"}}
        existing = {"projectId": "snapshot-2", "status": "indexed", "date": "",
                    "url": url + "roles", "article": url + "roles"}
        announcement = {**existing, "projectId": "snapshot-1", "date": "2026-02-26",
                        "url": url, "article": "https://www.miyoushe.com/hna/article/73558158"}
        report = {"year": 2026, "through": "2026-12-01", "events": [announcement, existing]}
        for _ in range(2):
            publisher.update_snapshot_report(report, {"projectAliases": {}}, {}, manifests)
            self.assertEqual(report["counts"], {"snapshotOnly": 1, "indexed": 2})
            indexed = [r for r in report["events"] if r["status"] == "indexed"]
            self.assertCountEqual([r["projectId"] for r in indexed], ["snapshot-1", "snapshot-2"])
            for row in indexed:
                self.assertEqual((row["article"], row["url"], row["date"], row["activityType"]),
                                 (manifests[row["projectId"]]["sourceUrl"], row["article"], "2026-11-30", "常设页快照"))
            self.assertEqual(announcement["snapshotId"], "snapshot-1")
            self.assertTrue(announcement["article"].endswith("73558158"))

    def test_specific_activity_metadata_wins_when_republishing_existing_assets(self):
        ident = "zzz-web-52983cce3e99"
        src = publisher.ROOT
        seed = next(r for r in inventory.read_json(src / "scripts/importer/confirmed-entries.json")
                    if r.get("display") and "箱庭之内" in r["title"])
        with TemporaryDirectory() as temp, patch.object(publisher, "ROOT", Path(temp)):
            root = Path(temp)
            folder = root / "projects" / ident
            shutil.copytree(src / "projects" / ident, folder)
            manifest = inventory.read_json(folder / "manifest.json")
            manifest.update(title="测试招募", kind="官方网页")
            inventory.write_json(folder / "manifest.json", manifest)
            cover = manifest["cover"]
            index = folder / "spine/index.json"
            before = index.read_bytes()
            inventory.write_json(root / "catalog.json", {"projects": [{"id": ident, "manifest": f"projects/{ident}/manifest.json"}]})
            inventory.write_json(root / "scripts/importer/snapshot-attributions.json", [])
            inventory.write_json(root / "scripts/importer/confirmed-entries.json", [seed])
            cache = root / ".cache/annual-2024"
            inventory.write_json(cache / "versions.json", {})
            row = {**seed, "title": "测试招募", "key": "8|活动", "cover": "", "region": "cn",
                   "article": "https://www.miyoushe.com/zzz/article/50400991"}
            inventory.write_json(cache / "entries.json", [row])
            path = scanner.result_path(cache, row)
            items = json.loads(before)["items"]
            inventory.write_json(path, {"status": "detected", "url": seed["url"], "items": items})
            inventory.write_json(cache / "verified" / path.name,
                                 {"signature": hashlib.sha256(path.read_bytes()).hexdigest(), "accepted": len(items)})
            for _ in range(2):
                publisher.publish("2024-12-31", "2026-12-01")
                current = inventory.read_json(folder / "manifest.json")
                self.assertEqual((current["title"], current["kind"]), (seed["title"], seed["activityType"]))
                self.assertEqual(current["officialArticle"]["url"], seed["article"])
                self.assertEqual((current["cover"]["url"], current["cover"]["sourceUrl"]), (cover["url"], cover["sourceUrl"]))
                self.assertEqual(index.read_bytes(), before)
                event, = inventory.read_json(root / "public/history/2024.json")["events"]
                self.assertEqual((event["projectId"], event["title"], event["activityType"]), (ident, seed["title"], seed["activityType"]))
                self.assertEqual(event["referringArticle"], row["article"])

    def test_legacy_alias_is_excluded_from_catalog_and_report(self):
        url = "https://sr.mihoyo.com/ad"
        article = "https://www.miyoushe.com/sr/article/42"
        records = [{"id": "legacy", "snapshotId": "current", "url": url, "article": article}]
        catalog = {"projects": [{"id": "legacy"}, {"id": "current"}, {"id": "game"}]}
        sources = publisher.apply_snapshot_attributions(catalog, records)
        self.assertEqual([r["id"] for r in catalog["projects"]], ["current", "game"])
        manifests = {
            "current": {"game": "星铁", "snapshot": {"sequence": 1}, "eventDate": "2026-01-01", "sourceUrl": url},
            "game": {"game": "星铁", "eventDate": "2024-01-01", "sourceUrl": "https://act.mihoyo.com/shared-template"},
        }
        row = {"url": url, "article": article, "date": "2024-01-01", "status": "indexed"}
        report = {"year": 2024, "events": [
            {**row, "projectId": "legacy"}, {**row, "projectId": "current"},
            {**row, "status": "empty"}, {**row, "projectId": "game", "url": manifests["game"]["sourceUrl"]},
            {**row, "date": "", "article": url, "projectId": "current"},
        ], "hoyoNews": {"coverage": [{"game": "星铁", "projects": 2}]}}
        for _ in range(2):
            publisher.update_snapshot_report(report, catalog, sources, manifests)
            self.assertEqual(report["counts"], {"snapshotOnly": 2, "indexed": 2, "empty": 1})
            self.assertEqual(report["hoyoNews"]["coverage"][0]["projects"], 1)
            self.assertNotIn("projectId", report["events"][0])
            self.assertEqual(report["events"][0]["snapshotId"], "current")
            self.assertEqual(report["events"][0]["article"], article)

    def test_catalog_corrections_match_every_archived_resource(self):
        root = publisher.ROOT
        records = inventory.read_json(root / "scripts/importer/snapshot-attributions.json")
        self.assertGreater(len(records), 0)
        for record in records:
            with self.subTest(project=record["id"]):
                def assets(ident):
                    index = inventory.read_json(root / "projects" / ident / "spine/index.json")
                    return publisher.snapshot_assets(index["items"])
                self.assertEqual(assets(record["id"]), assets(record["snapshotId"]))
                self.assertTrue((root / "projects" / record["id"] / "index.html").is_file())

    def test_import_uses_public_parameters_only(self):
        base = "https://act.mihoyo.com/bbs/event/demo"
        source = base + "?accessToken=fixture&id=activity#/todos?session_token=fixture&tab=2"
        self.assertEqual(inventory.page_url(source), base + "?id=activity#/todos?tab=2")
        self.assertEqual(inventory.identity(source), inventory.identity(base + "?id=activity#/todos?tab=2"))

    def test_short_link_next_to_chinese_prose(self):
        url = "https://mhyurl.cn/lBWmJKdxk"
        row = {"title": "小活动", "snippet": url + "，还有机会受邀参与哦！"}
        self.assertEqual(inventory.linked(row), {url})
        self.assertEqual(inventory.page_url(url + "&utm_source=sns"), url)
        self.assertEqual(inventory.page_url(url + "点击参与"), url)

    async def test_expired_official_shortlink_is_unresolved(self):
        def redirect(request):
            self.assertEqual(request.url.host, "mhyurl.cn")
            return httpx.Response(
                302,
                headers={
                    "location": "https://webstatic.mihoyo.com/short_link/404.html"
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(redirect))
        with patch.object(scanner.httpx, "AsyncClient", return_value=client):
            data = await scanner.recognize({"url": "https://mhyurl.cn/example"})
        self.assertEqual(data["status"], "unresolved")

    def test_folded_link_card_and_poster_are_preserved(self):
        from importer.campaigns import campaign_type, poster_urls
        from importer.news import miyoushe_body

        entry = "https://act.mihoyo.com/zzz/event/demo"
        poster = "https://upload-bbs.miyoushe.com/poster.png"
        inner = [
            {"insert": {"link_card": {"origin_url": entry, "title": "活动入口"}}},
            {"insert": {"image": poster}},
            {"insert": "前往活动网页"},
        ]
        delta = json.dumps([{"insert": {"fold": {"content": json.dumps(inner)}}}])
        row = {"title": "分享你的生日贺卡", "structured": delta}
        self.assertEqual(poster_urls(row), [poster])
        self.assertEqual(campaign_type(row), "生日互动")
        self.assertIn(entry, miyoushe_body({"structured_content": delta}))
        self.assertEqual(campaign_type({"title": "米游币抽抽乐－角色专场"}), "抽奖互动")
        self.assertEqual(campaign_type({**row, "title": "消息"}), "网页活动")

    def test_same_skeleton_can_belong_to_different_event_periods(self):
        base = "https://act.mihoyo.com/bbs/event/ccl/index.html?id="
        key = lambda url: publisher.group_signature(6, url, [])
        self.assertEqual(key(base + "first"), key(base + "first&mys_medium=sr"))
        self.assertNotEqual(key(base + "first"), key(base + "second"))

    def test_confirmed_entry_uses_its_own_anniversary(self):
        url = "https://act.mihoyo.com/bbs/event/coin/detail.html?biz=wd"
        key = "4|" + inventory.identity(url)
        entries = [
            {"gid": 4, "date": day, "title": day, "article": url, "url": url}
            for day in ("2024-01-17", "2023-01-18", "2022-11-24")
        ]
        editions = publisher.recurring_editions(entries)
        self.assertEqual(publisher.edition_for(editions, 4, url, "2023-01-18"), "2023-01-18")
        self.assertEqual(publisher.edition_for(editions, 4, url, "2022-11-24"), "2022-11-24")
        self.assertEqual(publisher.edition_for(editions, 3, url, "2023-01-18"), "")
        with TemporaryDirectory() as temp, patch.object(inventory, "ROOT", Path(temp)):
            root = Path(temp)
            inventory.write_json(root / "scripts/importer/confirmed-entries.json", entries)
            inventory.write_json(root / "catalog.json", {"projects": []})
            for entry in entries:
                cache = root / entry["date"][:4]
                result = inventory.build_list(cache, {}, entry["date"])
                self.assertEqual(result[key]["date"], entry["date"])

    def test_overseas_business_on_shared_domains_is_excluded(self):
        base = "https://act.mihoyo.com/sr/event/demo/index.html"
        self.assertIsNone(inventory.page_url(base + "?game_biz=hkrpg_os"))
        self.assertIsNone(inventory.page_url(base + "?game_biz=nap_global"))
        self.assertIsNone(
            inventory.page_url(
                "https://webstatic-sea.mihoyo.com/sr/event/demo/index.html"
            )
        )
        self.assertIsNotNone(inventory.page_url(base + "?game_biz=hkrpg_cn"))

    def test_untagged_article_can_link_a_direct_asset(self):
        url = "https://fastcdn.mihoyo.com/static/hero.skel"
        self.assertEqual(inventory.linked({"title": "角色展示", "snippet": url}), {url})

    def test_version_names_and_unmarked_permanent_pages(self):
        article = "https://www.miyoushe.com/ys/article/1"
        timeline = {"2": {"月之七": {"date": "2026-05-20", "article": article}}}
        self.assertEqual(
            publisher.version_for(2, "「月之七」更新说明", "", {}, article)[
                "gameVersion"
            ],
            "月之七",
        )
        self.assertEqual(
            publisher.version_for(2, "活动", "2026-05-22", timeline, article)[
                "versionSource"
            ],
            article,
        )
        self.assertEqual(
            publisher.version_for(2, "原神官网", "", timeline, article)["gameVersion"],
            "",
        )

    def test_colab_without_public_webpage_stays_in_inventory(self):
        from importer.campaigns import campaign_type

        self.assertEqual(
            campaign_type({"title": "原神 × 美团 限时联动", "snippet": ""}),
            "联动 / 联名",
        )
