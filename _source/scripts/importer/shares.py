"""Inspect miHoYo's public material shares using the code in the same announcement."""

import io
import re
import zipfile
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup


async def inspect_share(url, code):
    token = urlsplit(url).path.strip("/").split("/")[-1]
    base = "https://minas.mihoyo.com"
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        landing = await client.get(url)
        landing.raise_for_status()
        soup = BeautifulSoup(landing.content, "html.parser")
        form = soup.select_one("form:has(input[name=password])")
        if form:
            if not code:
                return {
                    "status": "unresolved",
                    "message": "官网网盘要求提取码，关联公告中未找到唯一公开提取码。",
                }
            data = {i["name"]: i.get("value", "") for i in form.select("input[name]")}
            data["password"] = code
            target = urljoin(str(landing.url), form.get("action") or "")
            if urlsplit(target).hostname != "minas.mihoyo.com":
                raise ValueError("网盘表单目标已改变")
            response = await client.post(
                target, data=data, headers={"Referer": str(landing.url)}
            )
            response.raise_for_status()
        pending = ["/"]
        visited = set()
        names = []
        unchecked = 0
        archives = 0
        while pending and len(visited) < 60:
            folder = pending.pop()
            if folder in visited:
                continue
            visited.add(folder)
            response = await client.get(
                f"{base}/api/v2.1/share-links/{token}/dirents/", params={"path": folder}
            )
            response.raise_for_status()
            for row in response.json()["dirent_list"]:
                path = (
                    row.get("file_path")
                    or row.get("folder_path")
                    or (
                        folder.rstrip("/")
                        + "/"
                        + (row.get("folder_name") or row.get("file_name", ""))
                    )
                )
                if row["is_dir"]:
                    pending.append(path)
                    continue
                names.append(path)
                if not re.search(r"\.(?:zip|7z|rar)$", path, re.I):
                    continue
                archives += 1
                if not path.lower().endswith(".zip"):
                    unchecked += 1
                    continue
                try:
                    async with client.stream(
                        "GET",
                        f"{base}/d/{token}/files/",
                        params={"p": path, "dl": 1},
                        headers={"Range": "bytes=-2097152"},
                    ) as part:
                        part.raise_for_status()
                        if (
                            part.status_code != 206
                            and int(row.get("size", 0)) > 2097152
                        ):
                            raise ValueError("不支持分段读取")
                        tail = bytearray()
                        async for chunk in part.aiter_bytes():
                            tail.extend(chunk)
                            if len(tail) > 2097152:
                                raise ValueError("目录过大")
                    with zipfile.ZipFile(io.BytesIO(tail)) as archive:
                        names.extend(archive.namelist())
                except (ValueError, httpx.HTTPError, zipfile.BadZipFile, OSError):
                    unchecked += 1
        matches = [
            s
            for s in names
            if re.search(r"\.skel$|\.atlas(?:\.txt)?$|(?:^|/)spine(?:/|\.)", s, re.I)
        ]
        return {
            "status": "unmatched"
            if matches
            else "unresolved"
            if unchecked or pending
            else "empty",
            "message": f"官方素材网盘核对 {len(names)} 个文件或目录项、{archives} 个压缩包，Spine 文件名线索 {len(matches)} 项。"
            + (f"仍有 {unchecked} 个压缩包未能读取文件清单。" if unchecked else "")
            + ("剩余子目录待核查。" if pending else ""),
            "shareFiles": len(names),
            "shareArchives": archives,
        }
