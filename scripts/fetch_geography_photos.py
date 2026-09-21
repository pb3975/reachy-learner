#!/usr/bin/env python3
"""Fetch the reviewed landmark photos from Wikimedia Commons with licence checks.

Laptop-only. For each reviewed (country, Commons file) pair the script asks the
Commons API for the file's licence metadata, refuses anything that is not CC0
or public domain, downloads one bounded thumbnail (never the multi-megabyte
original), and records the page URL, author, licence, licence URL, the
original's SHA-1 as reported by Commons, the downloaded bytes' SHA-256, and
the retrieval date in the provenance manifest read by the asset builder and the
tests. The application, the Pi, and the board never download anything.
"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reachy_learning.curriculum.geography.bank import COUNTRIES  # noqa: E402

API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "reachy-learning-buddy geography assets (educational; repository owner contact via GitHub)"
OUTPUT = ROOT / "src" / "reachy_learning" / "web" / "static" / "geography"
MANIFEST = OUTPUT / "landmark-photos.json"
THUMB_WIDTH = 640
STORED_WIDTH = 480
STORED_QUALITY = 82
ACCEPTED_LICENSES = {"cc0", "public domain", "pd"}

# Reviewed on 2026-09-05: each file shows the bank's landmark plainly and the
# Commons page states CC0 or public domain. The script re-checks the licence.
REVIEWED_FILES: dict[str, str] = {
    "united-states": "File:Statue of Liberty 7.jpg",
    "canada": "File:CN Tower, Toronto, Canada (Unsplash).jpg",
    "mexico": "File:Kukulcán pyramid.jpg",
    "brazil": "File:Christ the Redeemer on Corcovado Mountain, Rio de Janeiro, Brazil.jpg",
    "united-kingdom": "File:Big Ben in the sun.jpg",
    "france": "File:Tour Eiffel vue du Champ-de-Mars.jpg",
    "italy": "File:Leaning Tower of Pisa, 2023.jpg",
    "egypt": "File:Pyramids in Giza - Egypt.jpg",
    "india": "File:Taj Mahal 2018.jpg",
    "china": "File:Great Wall of China July 2006.JPG",
    "japan": "File:Mount Fuji at sunset, March 2025.jpg",
    "australia": "File:The Sydney Opera House (9342488636).jpg",
}


def _get(url: str, *, binary: bool = False) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 429 and attempt < 4:
                time.sleep(5.0 * (attempt + 1))
                continue
            raise
    raise SystemExit(f"Commons kept rate-limiting {url}")


def _strip_html(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def file_metadata(title: str) -> dict:
    query = urllib.parse.urlencode(
        {
            "action": "query", "format": "json", "titles": title, "prop": "imageinfo",
            "iiprop": "extmetadata|url|sha1|size|mime",
            "iiextmetadatafilter": "LicenseShortName|License|LicenseUrl|Artist|Credit|ImageDescription|DateTimeOriginal",
            "iiurlwidth": str(THUMB_WIDTH),
        }
    )
    payload = json.loads(_get(f"{API}?{query}"))
    pages = list(payload["query"]["pages"].values())
    if len(pages) != 1 or "imageinfo" not in pages[0]:
        raise SystemExit(f"Commons has no such file: {title}")
    info = pages[0]["imageinfo"][0]
    extra = {key: _strip_html(str(value.get("value", ""))) for key, value in info.get("extmetadata", {}).items()}
    return {
        "title": pages[0]["title"],
        "page_url": info["descriptionurl"],
        "original_url": info["url"],
        "original_sha1": info["sha1"],
        "original_size": [info["width"], info["height"]],
        "mime": info["mime"],
        "thumb_url": info["thumburl"],
        "thumb_size": [info["thumbwidth"], info["thumbheight"]],
        "license_short": extra.get("LicenseShortName", ""),
        "license": extra.get("License", ""),
        "license_url": extra.get("LicenseUrl", ""),
        "artist": extra.get("Artist", ""),
        "credit": extra.get("Credit", ""),
        "description": extra.get("ImageDescription", "")[:200],
    }


def license_is_open(meta: dict) -> bool:
    short = meta["license_short"].casefold()
    code = meta["license"].casefold()
    return short in ACCEPTED_LICENSES or code.startswith(("cc0", "pd"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check-only", action="store_true", help="verify licences without downloading")
    args = parser.parse_args()
    keys = {country.key for country in COUNTRIES}
    if set(REVIEWED_FILES) != keys:
        raise SystemExit(f"Reviewed files do not match the bank's countries: {sorted(keys ^ set(REVIEWED_FILES))}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for country in COUNTRIES:
        title = REVIEWED_FILES[country.key]
        meta = file_metadata(title)
        if not license_is_open(meta):
            raise SystemExit(f"{title} is not CC0/public domain on Commons: {meta['license_short']!r} / {meta['license']!r}")
        if not meta["mime"].startswith("image/"):
            raise SystemExit(f"{title} is not a bitmap image")
        entry = {
            "picture": country.landmark_picture,
            "country": country.name,
            "landmark": country.landmark,
            "landmark_reference": country.landmark_source,
            **{key: meta[key] for key in ("title", "page_url", "original_url", "original_sha1", "original_size", "license_short", "license", "license_url", "artist", "credit", "description")},
            "retrieval_date": date.today().isoformat(),
            "file": f"{country.landmark_picture}.jpg",
            "modifications": (
                f"Commons-rendered {meta['thumb_size'][0]}x{meta['thumb_size'][1]} JPEG thumbnail of the original, "
                f"auto-oriented, resized to fit {STORED_WIDTH}x{STORED_WIDTH} and re-encoded at JPEG quality {STORED_QUALITY} "
                "with metadata stripped by ImageMagick 7; the ESP32 asset is a centre-cropped palette image derived from it."
            ),
        }
        print(f"{country.name:14} {meta['license_short']:14} {title}")
        if not args.check_only:
            time.sleep(1.5)
            blob = _get(meta["thumb_url"], binary=True)
            entry["thumb_sha256"] = hashlib.sha256(blob).hexdigest()
            magick = shutil.which("magick")
            if magick is None:
                raise SystemExit("ImageMagick 7 (`magick`) is required to store the photos")
            stored = subprocess.run(
                [magick, "-", "-auto-orient", "-resize", f"{STORED_WIDTH}x{STORED_WIDTH}>", "-strip", "-quality", str(STORED_QUALITY), "jpg:-"],
                input=blob, check=True, stdout=subprocess.PIPE,
            ).stdout
            destination = OUTPUT / entry["file"]
            destination.write_bytes(stored)
            entry["thumb_size"] = meta["thumb_size"]
            entry["bytes"] = len(stored)
            entry["sha256"] = hashlib.sha256(stored).hexdigest()
        entries.append(entry)
        time.sleep(1.5)
    if not args.check_only:
        manifest = {
            "source": "Wikimedia Commons",
            "source_url": "https://commons.wikimedia.org/",
            "license_policy": "Only files whose Commons metadata reports CC0 or public domain are accepted; the licence is re-checked by scripts/fetch_geography_photos.py on every fetch.",
            "thumbnail_width": THUMB_WIDTH,
            "assets": entries,
        }
        MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {len(entries)} photos and {MANIFEST.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
