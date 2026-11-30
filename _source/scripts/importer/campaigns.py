"""Find temporary campaigns and read QR codes in their public announcement posters."""

import asyncio
import hashlib
import io
import json
import re

import httpx
import zxingcpp
from PIL import Image

from .urls import http_url
from .year_sources import read_json, write_json

COLLAB = re.compile(r"联动|联名|跨界|携手|快闪|[×✕]")
PLAY = re.compile(
    r"小游戏|小程序|小网页|互动游戏|网页游戏|限时互动|扫码参与|扫码体验|长按识别"
)


def article_text(row):
    try:
        blocks = json.loads(row.get("structured") or "[]")
        if isinstance(blocks, list):
            return (
                row.get("snippet", "")
                + " "
                + "".join(
                    b["insert"]
                    for b in blocks
                    if isinstance(b, dict) and isinstance(b.get("insert"), str)
                )
            )
    except ValueError:
        pass
    return row.get("snippet", "")


def campaign_type(row):
    title = row["title"]
    body = article_text(row)
    if COLLAB.search(title):
        return "联动 / 联名"
    if PLAY.search(title + " " + body):
        return "小游戏 / 互动"
    if "网页活动" in title or "H5" in title.upper():
        return "网页活动"
    return ""


def poster_urls(row):
    try:
        blocks = json.loads(row.get("structured") or "[]")
    except ValueError:
        return []
    result = set()
    for block in blocks if isinstance(blocks, list) else ():
        insert = block.get("insert") if isinstance(block, dict) else None
        url = insert.get("image") if isinstance(insert, dict) else None
        if isinstance(url, str) and http_url(url):
            result.add(url)
    return sorted(result)


def decode(content):
    with Image.open(io.BytesIO(content)) as image:
        # Long campaign posters can contain several independent QR codes.
        image.thumbnail((1800, 24000))
        found = set()
        for top in range(0, image.height, 1550):
            tile = image.crop(
                (0, top, image.width, min(image.height, top + 1950))
            ).convert("L")
            for code in zxingcpp.read_barcodes(
                tile, formats=zxingcpp.BarcodeFormat.QRCode
            ):
                if code.text.startswith(
                    ("https://", "http://", "weixin://", "#小程序://", "alipays://")
                ):
                    found.add(code.text)
        return sorted(found)


async def posters(cache, rows, year):
    sem = asyncio.Semaphore(4)
    work = {}
    for row in rows.values():
        if row["date"][:4] == year and campaign_type(row):
            for url in poster_urls(row):
                work.setdefault(url, []).append(row)
    async with httpx.AsyncClient(timeout=12, follow_redirects=True) as client:

        async def inspect(url, articles):
            path = (
                cache / "posters" / (hashlib.sha256(url.encode()).hexdigest() + ".json")
            )
            result = read_json(path, {})
            if not result or result.get("error"):
                async with sem:
                    try:
                        async with client.stream("GET", url) as response:
                            response.raise_for_status()
                            data = bytearray()
                            async for chunk in response.aiter_bytes():
                                data.extend(chunk)
                                if len(data) > 20_000_000:
                                    raise ValueError("海报超出读取大小")
                        result = {"links": await asyncio.to_thread(decode, data)}
                    except (
                        httpx.HTTPError,
                        OSError,
                        ValueError,
                        RuntimeError,
                        Image.DecompressionBombError,
                    ) as exc:
                        result = {"error": type(exc).__name__}
                    write_json(path, result)
            for row in articles:
                row.setdefault("qrLinks", []).extend(result.get("links", []))
                row["postersRead"] = row.get("postersRead", 0) + int("links" in result)

        await asyncio.gather(
            *(inspect(url, articles) for url, articles in work.items())
        )
