import json
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from importer import hoyonews


class HoyoNewsTests(unittest.IsolatedAsyncioTestCase):
    def test_domestic_channels_only(self):
        config = ",".join(
            game
            + ":{displayName:`游戏`,channels:{web_cn:{apiBase:X.CN,newsDetailLink:`https://cn/{id}`},web_os:{apiBase:X.OS,newsDetailLink:`https://os/{id}`}}}"
            for game in hoyonews.GIDS
        )
        sources = hoyonews.channels(config)
        self.assertEqual(set(sources), {game + ".web_cn" for game in hoyonews.GIDS})
        with self.assertRaises(ValueError):
            hoyonews.channels(config.replace("web_cn:", "unknown:"))

    def test_article_preserves_links_and_posters(self):
        entry = {"key": "zzz.web_cn-123", "remoteId": "123", "title": "活动"}
        row = hoyonews.article(
            entry,
            '<a href="https://act.mihoyo.com/zzz/">进入</a><img src="https://upload.mihoyo.com/poster.png">',
            8,
            "https://zzz.mihoyo.com/news/{id}",
            "2026-01-01",
        )
        self.assertEqual(row["article"], "https://zzz.mihoyo.com/news/123")
        link, image = json.loads(row["structured"])
        self.assertEqual(link["attributes"]["link"], "https://act.mihoyo.com/zzz/")
        self.assertTrue(image["insert"]["image"].endswith("poster.png"))

    async def test_keyword_result_is_only_a_lead_for_the_original_id(self):
        def handler(request):
            hit = {
                "sourceKey": "wd.bilibili",
                "remoteId": "1",
                "matches": {"content": "限时<em>网页活动</em>"},
            }
            unrelated = {**hit, "remoteId": "2"}
            return httpx.Response(200, json={"data": {"list": [hit, unrelated]}})

        gap = {
            "key": "wd.bilibili-1",
            "gid": 4,
            "title": "公告",
            "date": "2026-02-03",
            "article": "https://www.bilibili.com/opus/1",
        }
        rows = {}
        with tempfile.TemporaryDirectory() as tmp:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as client:
                stats = await hoyonews.search_gaps(
                    client, Path(tmp), [gap], rows, "2026-11-30"
                )
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(gap["matchedTerms"], ["网页活动"])
        self.assertEqual(len(rows), 1)
        self.assertTrue(next(iter(rows.values()))["excerptOnly"])
