"""Find temporary campaigns and read QR codes in their public announcement posters."""

import asyncio
import hashlib
import io
import re

import httpx
import zxingcpp
from PIL import Image

from .news import delta_blocks
from .urls import http_url
from .year_sources import read_json, write_json

COLLAB = re.compile(r"联动|联名|跨界|携手|快闪|[×✕]")
PLAY = re.compile(
    r"小游戏|小程序|小网页|互动游戏|网页游戏|限时互动|扫码参与|扫码体验|长按识别"
)


def article_text(row):
    text = [row.get("snippet", "")]
    for block in delta_blocks(row.get("structured")):
        insert = block.get("insert")
        if isinstance(insert, str):
            text.append(insert)
    return " ".join(text)


def campaign_type(row):
    title = row["title"]
    body = article_text(row)
    if COLLAB.search(title):
        return "联动 / 联名"
    if "抽抽乐" in title:
        return "抽奖互动"
    if re.search(r"生日(?:分享|贺卡|寄语|祝福网页)|分享生日", title):
        return "生日互动"
    if PLAY.search(title + " " + body):
        return "小游戏 / 互动"
    if re.search(
        r"网页活动|分享H5|H5活动|活动H5|前往活动网页|点击进入网页",
        title + " " + body,
        re.I,
    ):
        return "网页活动"
    return ""


def poster_urls(row):
    result = set()
    for block in delta_blocks(row.get("structured")):
        insert = block.get("insert") if isinstance(block, dict) else None
        url = insert.get("image") if isinstance(insert, dict) else None
        if not isinstance(url, str):
            continue
        if normalized := http_url(url):
            result.add(normalized)
        elif re.fullmatch(r"https?://i[0-9]+\.hdslb\.com/bfs/[^\s]+", url):
            result.add("https://" + url.split("://", 1)[1])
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
