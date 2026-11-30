import copy
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
watcher = importlib.import_module("watch-pages")


class WatchPageTests(unittest.IsolatedAsyncioTestCase):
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
