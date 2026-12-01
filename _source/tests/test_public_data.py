import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from importer.public_data import public_data, strip_private_parameters


class PublicDataTests(unittest.TestCase):
    def test_keeps_query_order_encoding_and_fragment_route(self):
        first, second = "accessToken", "session_token"
        url = f"https://example.test/?id=a%2fb&{first}=sample&biz=x+y#/role?{second}=sample&cid=7"
        expected = "https://example.test/?id=a%2fb&biz=x+y#/role?cid=7"
        self.assertEqual(strip_private_parameters(url), expected)
        self.assertEqual(strip_private_parameters(expected), expected)
        plain = "https://example.test/?authkey_ver=1&auth_appid=demo&id=1&id=2&pid=a%2Bb"
        self.assertEqual(strip_private_parameters(plain), plain)

    def test_scrubs_notes_nested_urls_html_and_alias_keys(self):
        key = "%61ccess%54oken"
        url = f"https://example.test/?{key}=sample"
        tree = {url: {"note": f"见 {url}，继续核对", "account_token": "sample"}}
        self.assertEqual(public_data(tree), {"https://example.test/": {"note": "见 https://example.test/，继续核对"}})
        field = "sessionId" + "%3dsample%26"
        nested = f"https://example.test/?back=https%3a%2f%2fexample.test%2f%3f{field}event_id%3d42"
        self.assertEqual(strip_private_parameters(nested), nested.replace(field, ""))
        cookie = "cookie_token_v2"
        escaped = f"https://example.test/?cid=1&amp;{cookie}=sample&amp;pid=2"
        self.assertEqual(strip_private_parameters(escaped), "https://example.test/?cid=1&amp;pid=2")
