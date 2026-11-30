"""Verify indexed groups against their live official CDN with the site's runtimes."""

import argparse
import hashlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from importer.year_sources import read_json, write_json


def verify(path):
    data = read_json(path)
    if not data.get("items"):
        return
    proof = path.parent.parent / "verified" / path.name
    signature = hashlib.sha256(path.read_bytes()).hexdigest()
    saved = read_json(proof, {})
    if saved.get("signature") == signature and not saved.get("rejected"):
        return
    ids = [r["id"] for r in data["items"]]
    try:
        proc = subprocess.run(
            ["node", "scripts/verify-resources.mjs", "--index", str(path)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=240,
        )
        rejected = (
            re.findall(r"^scan/([^:]+):", proc.stderr, re.M) if proc.returncode else []
        )
        if proc.returncode and not rejected:
            rejected = ids
        note = proc.stderr[:260] if rejected else ""
    except subprocess.TimeoutExpired:
        rejected = ids
        note = "运行时核验超时"
    write_json(
        proof,
        {
            "signature": signature,
            "accepted": len(ids) - len(rejected),
            "rejected": rejected,
            "note": note,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--year", type=int, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    cache = root / ".cache" / f"annual-{args.year}"
    paths = [
        cache / "scans" / (hashlib.sha256(row["key"].encode()).hexdigest() + ".json")
        for row in read_json(cache / "entries.json")
        if row.get("region") == "cn"
    ]
    with ThreadPoolExecutor(2) as executor:
        list(executor.map(verify, (p for p in paths if p.is_file())))
