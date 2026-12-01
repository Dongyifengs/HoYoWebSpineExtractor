import copy
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
watcher = importlib.import_module("watch-pages")


class WatchPageTests(unittest.IsolatedAsyncioTestCase):
    def test_asset_directory_does_not_lead_to_unrelated_site_fallback(self):
        url = "https://sr.mihoyo.com/cloud/"
        scanner = watcher.sync.Scanner(url)
        scanner.reference("Node.js/", url)
        scanner.reference("Node.js/?from=web", url)
        scanner.reference("assets/animation.js?v=2", url)
        self.assertEqual(scanner.refs, {url + "assets/animation.js?v=2"})

    async def test_broken_entry_script_keeps_last_snapshot(self):
        url = "https://sr.mihoyo.com/"
        source = b'<base href="/archive/"><script src="app.js"></script>'
        client = httpx.AsyncClient

        def respond(request):
            if str(request.url) == url:
                return httpx.Response(200, headers={"content-type": "text/html"}, content=source)
            self.assertEqual(str(request.url), url + "archive/app.js")
            return httpx.Response(404)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            watcher.write_json(root / "watch-pages.json", [{"gameId": 6, "url": url, "title": "官网"}])
            watcher.write_json(root / "catalog.json", {"projects": [{"id": "first"}]})
            previous = {"pages": {url: [{"signature": "prior", "count": 1, "projectId": "first"}]}}
            watcher.write_json(root / "watch-history.json", previous)
            transport = httpx.MockTransport(respond)
            with (
                patch.object(watcher, "ROOT", root),
                patch.object(httpx, "AsyncClient", side_effect=lambda **kw: client(transport=transport, **kw)),
            ):
                self.assertEqual(await watcher.watch("2026-12-15"), 1)
            self.assertEqual(watcher.read_json(root / "watch-history.json"), previous)
            self.assertEqual(watcher.read_json(root / "catalog.json")["projects"], [{"id": "first"}])

    async def test_append_change_preserve_first_snapshot_and_skip_identical_content(
        self,
    ):
        url = "https://sr.mihoyo.com/"
        group = {
            "id": "hero",
            "skeleton": {"url": url + "a.json", "contentSha256": "original"},
            "atlas": {"url": url + "hero.atlas", "contentSha256": "atlas"},
            "textures": [
                {"url": url + "image.png", "page": "hero.png", "contentSha256": "image"}
            ],
        }
        moved = copy.deepcopy(group)
        moved["skeleton"]["url"] = url + "b.json"
        changed = copy.deepcopy(moved)
        changed["skeleton"]["contentSha256"] = "replacement"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            template = root / "projects/nicoles-tea-party/index.html"
            template.parent.mkdir(parents=True)
            template.write_text(
                '<title>测试</title><html data-project="nicoles-tea-party">', "utf8"
            )
            watcher.write_json(root / "catalog.json", {"projects": []})
            watcher.write_json(
                root / "watch-pages.json", [{"gameId": 6, "url": url, "title": "官网"}]
            )
            responses = [([item], {}) for item in (group, moved, changed)]
            with (
                patch.object(watcher, "ROOT", root),
                patch.object(watcher.annual, "ROOT", root),
                patch.object(watcher.sync, "extract", AsyncMock(side_effect=responses)),
                patch.object(watcher, "verify"),
            ):
                await watcher.watch("2026-11-30")
                path = root / "catalog.json"
                before = path.read_bytes()
                first = watcher.read_json(path)["projects"][0]["id"]
                index = root / "projects" / first / "spine/index.json"
                original = index.read_bytes()
                await watcher.watch("2026-12-15")
                self.assertEqual(path.read_bytes(), before)
                await watcher.watch("2026-12-30")
                self.assertEqual(index.read_bytes(), original)
                self.assertEqual(len(watcher.read_json(path)["projects"]), 2)
