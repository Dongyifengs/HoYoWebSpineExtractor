import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
inventory = importlib.import_module("audit-year")
scanner = importlib.import_module("scan-year")
publisher = importlib.import_module("publish-year")


class AnnualTests(unittest.IsolatedAsyncioTestCase):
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
