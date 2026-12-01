import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
publisher = importlib.import_module("publish-year")


class WishboxTests(unittest.TestCase):
    def test_previous_report_merges_only_proven_aliases_and_retains_index(self):
        folder = "https://webstatic.mihoyo.com/bbs/event/mihoyo-coin/"
        index = folder + "index.html?biz=sr&utm_source=mys"
        detail = folder + "detail.html?biz=sr"
        seed = {"gid": 6, "date": "2024-01-17", "article": "https://www.miyoushe.com/sr/article/48038343",
                "wishboxIndex": index, "url": detail}
        seed["occurrences"] = [
            {"date": seed["date"], "article": seed["article"], "title": "星穹铁道奖品上新"},
            {"date": "2024-05-15", "article": "https://www.miyoushe.com/sr/article/second", "title": "五月奖品上新"},
        ]
        views = publisher.verified_wishbox_views([seed])
        row = {"date": seed["date"], "article": seed["article"], "game": "崩坏：星穹铁道",
               "status": "indexed", "projectId": "verified-prize", "url": detail}
        different = [{**row, "article": row["article"] + "1"}, {**row, "date": "2024-03-17"},
                     {**row, "url": folder + "detail.html?biz=bh3"}, {**row, "url": folder + "rule.html?biz=sr"}]
        report = {"year": 2024, "events": [row.copy(), {**row, "url": index, "attempts": 2},
                  {**row, "url": index, "status": "unmatched", "projectId": None}, *different]}
        for _ in range(2):
            publisher.update_snapshot_report(report, {"projectAliases": {}}, {}, {}, views)
            self.assertEqual(report["counts"], {"indexed": 5})
            self.assertEqual(report["events"][0]["entryUrl"], index)
            self.assertEqual(report["events"][0]["url"], detail)
            self.assertEqual(report["events"][0]["occurrences"], seed["occurrences"])
            self.assertEqual(report["events"][0]["attempts"], 2)
            self.assertEqual(report["events"][1:], different)
        separate = publisher.merge_wishbox_events([row, {**row, "projectId": "second-project"}], views)
        self.assertEqual(len(separate), 2)
        self.assertEqual(publisher.verified_wishbox_views([{**seed, "url": folder + "rule.html?biz=sr"}]), {})
