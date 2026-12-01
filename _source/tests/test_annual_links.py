import importlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
inventory = importlib.import_module("audit-year")


class AnnualLinksTests(unittest.TestCase):
    def test_nested_links_keep_activity_ids_and_domestic_game(self):
        root = "https://webstatic.mihoyo.com/bbs/event/test/index.html?from=mys"
        domestic = root + "&id=123&game_biz=nxx_cn"
        overseas = root + "&id=456&game_biz=nxx_global"
        card = {"insert": {"link_card": {"origin_url": domestic, "landing_url": overseas}}}
        content = json.dumps([card]).replace("&", r"\u0026")
        fold = {"insert": {"fold": {"content": content}}}
        structure = json.dumps([{"insert": {"fold": {"content": json.dumps([fold])}}}])
        result = inventory.linked({"title": "联动活动", "structured": structure})
        self.assertEqual(result, {domestic})

    def test_plain_text_and_simple_links_remain_supported(self):
        a = "https://act.mihoyo.com/ys/event/a/index.html"
        b = "https://act.mihoyo.com/ys/event/b/index.html"
        row = {"title": "网页活动", "structured": "活动网页 " + a, "snippet": b}
        self.assertEqual(inventory.linked(row), {a, b})
