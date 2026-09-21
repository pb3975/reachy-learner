#!/usr/bin/env python3
"""Reproducibly convert approved ASL cards, curriculum pictures, and geography pictures into bounded LVGL assets.

ASL cards become 8-bit alpha masks (recoloured on the board). The curriculum
pictures (the emoji the math and phonics questions show) are rasterised once
from the locally installed, openly licensed Noto Color Emoji font: the 64 px
size as RGB565 plus 8-bit alpha (it is zoomed on the board, which LVGL only
does for true-colour images) and the 120 px size as an 8-bit palette image
with alpha, which is a third of the size and is never transformed. The
geography pictures are state outlines, world maps, and country flags from
public-domain Natural Earth data and the Noto font, plus the CC0/public-domain
landmark photos fetched by scripts/fetch_geography_photos.py. Every step records
source, licence, and hashes in a provenance manifest; the firmware never
downloads anything, and the child page serves the same pictures as static files.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import string
import struct
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from reachy_learning.curriculum.geography.bank import CONTINENTS, COUNTRIES, OCEANS, STATES  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "reachy_learning" / "web" / "static" / "asl"
OUTPUT = ROOT / "firmware" / "esp32" / "main" / "assets" / "asl"
GENERATED_C = ROOT / "firmware" / "esp32" / "main" / "generated" / "asl_assets.c"
PROVENANCE = ROOT / "firmware" / "esp32" / "assets" / "ASL_PROVENANCE.json"
WIDTH = 135
HEIGHT = 160

# Curriculum pictures: every emoji the math and phonics banks can emit
# (src/reachy_learning/curriculum/{math,phonics}/questions.py) — the counting
# sets, the twenty-six letter example words, and every reviewed CVC word. Names
# double as the firmware lookup for the phonics example words, so a name here
# must match the curriculum's `example`/word spelling exactly.
# tests/test_display_labels.py fails if the curriculum grows past this tuple.
PICTURES = (
    ("apple", "\U0001f34e"),
    ("ball", "\u26bd"),
    ("balloon", "\U0001f388"),
    ("bat", "\U0001f987"),
    ("bed", "\U0001f6cf\ufe0f"),
    ("bin", "\U0001f5d1\ufe0f"),
    ("box", "\U0001f4e6"),
    ("bug", "\U0001f41b"),
    ("bus", "\U0001f68c"),
    ("can", "\U0001f96b"),
    ("cat", "\U0001f431"),
    ("cup", "\U0001f964"),
    ("dog", "\U0001f436"),
    ("egg", "\U0001f95a"),
    ("fish", "\U0001f41f"),
    ("fox", "\U0001f98a"),
    ("goat", "\U0001f410"),
    ("hat", "\U0001f3a9"),
    ("hen", "\U0001f414"),
    ("insect", "\U0001f41c"),
    ("jet", "\u2708\ufe0f"),
    ("juice", "\U0001f9c3"),
    ("key", "\U0001f511"),
    ("leaf", "\U0001f343"),
    ("log", "\U0001fab5"),
    ("moon", "\U0001f319"),
    ("mug", "\u2615"),
    ("net", "\U0001f945"),
    ("nose", "\U0001f443"),
    ("octopus", "\U0001f419"),
    ("pen", "\U0001f58a\ufe0f"),
    ("pig", "\U0001f437"),
    ("pin", "\U0001f4cc"),
    ("queen", "\U0001f451"),
    ("ring", "\U0001f48d"),
    ("star", "\u2b50"),
    ("sun", "\u2600\ufe0f"),
    ("turtle", "\U0001f422"),
    ("umbrella", "\u2602\ufe0f"),
    ("van", "\U0001f690"),
    ("watch", "\u231a"),
    ("yarn", "\U0001f9f6"),
    ("zebra", "\U0001f993"),
)
PICTURE_SIZES = (64, 120)
# 64 px pictures are zoomed on the board for the compact counting grid, so they
# stay RGB565+A8 (3 bytes per pixel); 120 px pictures are drawn 1:1 and use an
# 8-bit palette with alpha (1 byte per pixel plus a 1 KiB palette).
PICTURE_FORMATS = {64: "rgb565a", 120: "indexed8"}
PALETTE_BYTES = 256 * 4
EMOJI_FONT = Path("/usr/share/fonts/noto/NotoColorEmoji.ttf")
EMOJI_FONT_NAME = "Noto-Color-Emoji"
EMOJI_LICENSE = "SIL Open Font License 1.1 (OFL-1.1)"
EMOJI_SOURCE_URL = "https://github.com/googlefonts/noto-emoji"
PICTURE_OUTPUT = ROOT / "firmware" / "esp32" / "main" / "assets" / "pictures"
PICTURE_GENERATED_C = ROOT / "firmware" / "esp32" / "main" / "generated" / "picture_assets.c"
PICTURE_GENERATED_H = ROOT / "firmware" / "esp32" / "main" / "generated" / "picture_assets.h"
PICTURE_PROVENANCE = ROOT / "firmware" / "esp32" / "assets" / "PICTURE_PROVENANCE.json"
PICTURE_CMAKE = ROOT / "firmware" / "esp32" / "main" / "CMakeLists.txt"
CMAKE_BEGIN = "        # BEGIN generated picture assets (scripts/build_esp32_assets.py)"
CMAKE_END = "        # END generated picture assets"
VARIATION_SELECTOR = "\ufe0f"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rgba_to_indexed8(rgba: bytes) -> bytes:
    """Straight-alpha RGBA8888 with at most 256 distinct RGBA values -> LVGL LV_IMG_CF_INDEXED_8BIT.

    The payload is a 256-entry palette of lv_color32_t (blue, green, red, alpha
    bytes, in that order on the little-endian target) followed by one palette
    index per pixel. Index 0 is reserved for fully transparent.
    """
    palette: list[bytes] = [b"\x00\x00\x00\x00"]
    lookup: dict[bytes, int] = {palette[0]: 0}
    indices = bytearray()
    for index in range(0, len(rgba), 4):
        red, green, blue, alpha = rgba[index:index + 4]
        if alpha == 0:
            indices.append(0)
            continue
        key = bytes((blue, green, red, alpha))
        slot = lookup.get(key)
        if slot is None:
            if len(palette) >= 256:
                raise ValueError("More than 255 opaque colours; quantise harder")
            slot = len(palette)
            palette.append(key)
            lookup[key] = slot
        indices.append(slot)
    table = b"".join(palette) + b"\x00\x00\x00\x00" * (256 - len(palette))
    return table + bytes(indices)


def quantize(magick: str, source_args: list[str], width: int, height: int, *, colors: int = 255) -> bytes:
    """Render `source_args` at width x height with at most `colors` opaque RGBA values."""
    for budget in (colors, 224, 192, 160, 128):
        rgba = subprocess.run(
            [magick, *source_args, "-depth", "8", "+dither", "-colors", str(budget), "-depth", "8", "rgba:-"],
            check=True, stdout=subprocess.PIPE,
        ).stdout
        if len(rgba) != width * height * 4:
            raise SystemExit(f"Unexpected raster size for {source_args[-1]!r}: {len(rgba)}")
        distinct = {rgba[index:index + 4] for index in range(0, len(rgba), 4) if rgba[index + 3] != 0}
        if len(distinct) <= 255:
            return rgba
    raise SystemExit(f"Could not quantise {source_args[-1]!r} to 255 colours")


def rgba_to_rgb565a(rgba: bytes) -> bytes:
    """Straight-alpha RGBA8888 -> LVGL 8 LV_IMG_CF_TRUE_COLOR_ALPHA at 16-bit colour depth.

    Each pixel is RGB565 in native little-endian order followed by one alpha
    byte, which is what the pinned LVGL build (LV_COLOR_DEPTH=16, no colour
    swap) expects for embedded true-colour images with transparency.
    """
    out = bytearray()
    for index in range(0, len(rgba), 4):
        red, green, blue, alpha = rgba[index:index + 4]
        value = ((red >> 3) << 11) | ((green >> 2) << 5) | (blue >> 3)
        out += struct.pack("<HB", value, alpha)
    return bytes(out)


def render_emoji(magick: str, emoji: str, size: int) -> bytes:
    """Rasterise one emoji from the local font into a size x size RGBA buffer."""
    result = subprocess.run(
        [
            magick, "-background", "none", "-font", EMOJI_FONT_NAME, "-pointsize", "109",
            f"pango:{emoji}", "-trim", "+repage", "-resize", f"{size}x{size}",
            "-gravity", "center", "-extent", f"{size}x{size}", "-depth", "8", "rgba:-",
        ],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    if len(result) != size * size * 4:
        raise SystemExit(f"Unexpected raster size for {emoji!r} at {size}px")
    return result


def package_version(package: str) -> str | None:
    pacman = shutil.which("pacman")
    if pacman is None:
        return None
    query = subprocess.run([pacman, "-Q", package], capture_output=True, text=True, check=False)
    return query.stdout.strip() if query.returncode == 0 else None


def write_picture_embed_list() -> None:
    """Keep the firmware's EMBED_FILES picture block in step with PICTURES."""
    text = PICTURE_CMAKE.read_text(encoding="utf-8")
    if CMAKE_BEGIN not in text or CMAKE_END not in text:
        raise SystemExit(f"{PICTURE_CMAKE} is missing the generated picture markers")
    head, _, rest = text.partition(CMAKE_BEGIN)
    _, _, tail = rest.partition(CMAKE_END)
    lines = [
        f'        "assets/pictures/{name}-{size}.bin"'
        for name, _ in PICTURES
        for size in PICTURE_SIZES
    ]
    PICTURE_CMAKE.write_text(
        head + CMAKE_BEGIN + "\n" + "\n".join(lines) + "\n" + CMAKE_END + tail,
        encoding="utf-8",
    )


def emoji_args(emoji: str, width: int, height: int) -> list[str]:
    return [
        "-background", "none", "-font", EMOJI_FONT_NAME, "-pointsize", "109",
        f"pango:{emoji}", "-trim", "+repage", "-resize", f"{width}x{height}",
        "-gravity", "center", "-extent", f"{width}x{height}",
    ]


def check_emoji_font(magick: str) -> None:
    if not EMOJI_FONT.is_file():
        raise SystemExit(f"Noto Color Emoji font is missing: {EMOJI_FONT}")
    fonts = subprocess.run([magick, "-list", "font"], capture_output=True, text=True, check=False).stdout
    if f"Font: {EMOJI_FONT_NAME}" not in fonts:
        raise SystemExit(f"ImageMagick does not list the {EMOJI_FONT_NAME} font")


def build_pictures(magick: str) -> None:
    check_emoji_font(magick)
    PICTURE_OUTPUT.mkdir(parents=True, exist_ok=True)
    assets: list[dict[str, object]] = []
    for name, emoji in PICTURES:
        for size in PICTURE_SIZES:
            destination = PICTURE_OUTPUT / f"{name}-{size}.bin"
            if PICTURE_FORMATS[size] == "indexed8":
                destination.write_bytes(rgba_to_indexed8(quantize(magick, emoji_args(emoji, size, size), size, size)))
            else:
                destination.write_bytes(rgba_to_rgb565a(render_emoji(magick, emoji, size)))
            assets.append(
                {
                    "name": name,
                    "emoji": emoji,
                    "codepoints": [f"U+{ord(char):04X}" for char in emoji],
                    "size": size,
                    "format": PICTURE_FORMATS[size],
                    "output": destination.relative_to(ROOT).as_posix(),
                    "output_sha256": digest(destination),
                    "bytes": destination.stat().st_size,
                }
            )

    lines = [
        "/* Generated by scripts/build_esp32_assets.py; do not edit. */",
        '#include "picture_assets.h"',
        "",
        "#include <string.h>",
        "#include <strings.h>",
        "",
    ]
    for name, _ in PICTURES:
        for size in PICTURE_SIZES:
            symbol = f"_binary_{name}_{size}_bin"
            indexed = PICTURE_FORMATS[size] == "indexed8"
            color_format = "LV_IMG_CF_INDEXED_8BIT" if indexed else "LV_IMG_CF_TRUE_COLOR_ALPHA"
            data_size = PALETTE_BYTES + size * size if indexed else size * size * 3
            lines.extend(
                [
                    f"extern const unsigned char {symbol}_start[] asm(\"{symbol}_start\");",
                    f"static const lv_img_dsc_t picture_{name}_{size} = {{",
                    f"    .header = {{.cf = {color_format}, .always_zero = 0, .w = {size}, .h = {size}}},",
                    f"    .data_size = {data_size},",
                    f"    .data = {symbol}_start,",
                    "};",
                    "",
                ]
            )
    lines.extend(
        [
            "typedef struct {",
            "    const char *emoji;",
            "    const char *word;",
            "    const lv_img_dsc_t *small;",
            "    const lv_img_dsc_t *large;",
            "} picture_entry_t;",
            "",
            "/* Emoji strings are UTF-8 byte escapes; a trailing variation selector is ignored on lookup. */",
            "static const picture_entry_t PICTURES[] = {",
        ]
    )
    for name, emoji in PICTURES:
        plain = emoji.replace(VARIATION_SELECTOR, "")
        escaped = "".join(f"\\x{byte:02x}" for byte in plain.encode("utf-8"))
        lines.append(f'    {{"{escaped}", "{name}", &picture_{name}_{PICTURE_SIZES[0]}, &picture_{name}_{PICTURE_SIZES[1]}}},')
    lines.extend(
        [
            "};",
            "",
            "#define PICTURE_COUNT (sizeof(PICTURES) / sizeof(PICTURES[0]))",
            "",
            "static size_t strip_variation_selector(const char *emoji, char *output, size_t size)",
            "{",
            "    size_t used = 0;",
            "    for (size_t index = 0; emoji[index] != '\\0' && used + 1 < size; ++index) {",
            "        if ((unsigned char)emoji[index] == 0xEF && (unsigned char)emoji[index + 1] == 0xB8 &&",
            "            (unsigned char)emoji[index + 2] == 0x8F) {",
            "            index += 2;",
            "            continue;",
            "        }",
            "        output[used++] = emoji[index];",
            "    }",
            "    output[used] = '\\0';",
            "    return used;",
            "}",
            "",
            "const lv_img_dsc_t *rlb_picture_asset(const char *emoji, bool large)",
            "{",
            "    if (emoji == NULL) {",
            "        return NULL;",
            "    }",
            "    char plain[24];",
            "    if (strip_variation_selector(emoji, plain, sizeof(plain)) == 0) {",
            "        return NULL;",
            "    }",
            "    for (size_t index = 0; index < PICTURE_COUNT; ++index) {",
            "        if (strcmp(PICTURES[index].emoji, plain) == 0) {",
            "            return large ? PICTURES[index].large : PICTURES[index].small;",
            "        }",
            "    }",
            "    return NULL;",
            "}",
            "",
            "const lv_img_dsc_t *rlb_picture_for_word(const char *word, bool large)",
            "{",
            "    if (word == NULL) {",
            "        return NULL;",
            "    }",
            "    for (size_t index = 0; index < PICTURE_COUNT; ++index) {",
            "        if (strcasecmp(PICTURES[index].word, word) == 0) {",
            "            return large ? PICTURES[index].large : PICTURES[index].small;",
            "        }",
            "    }",
            "    return NULL;",
            "}",
            "",
            "size_t rlb_picture_count(void)",
            "{",
            "    return PICTURE_COUNT;",
            "}",
            "",
            "const char *rlb_picture_word(size_t index)",
            "{",
            "    return index < PICTURE_COUNT ? PICTURES[index].word : NULL;",
            "}",
            "",
        ]
    )
    PICTURE_GENERATED_C.write_text("\n".join(lines), encoding="utf-8")
    PICTURE_GENERATED_H.write_text(
        "\n".join(
            [
                "/* Generated by scripts/build_esp32_assets.py; do not edit. */",
                "#pragma once",
                "",
                "#include <stdbool.h>",
                "#include <stddef.h>",
                "",
                '#include "lvgl.h"',
                "",
                "/* Curriculum picture (RGB565 + alpha) for an emoji string, or NULL. */",
                "const lv_img_dsc_t *rlb_picture_asset(const char *emoji, bool large);",
                "/* The same picture looked up by its example word (\"ball\", \"moon\", ...). */",
                "const lv_img_dsc_t *rlb_picture_for_word(const char *word, bool large);",
                "size_t rlb_picture_count(void);",
                "const char *rlb_picture_word(size_t index);",
                "",
            ]
        ),
        encoding="utf-8",
    )
    write_picture_embed_list()
    magick_version = subprocess.run([magick, "-version"], capture_output=True, text=True, check=False).stdout.splitlines()[0]
    manifest = {
        "source_font": EMOJI_FONT.as_posix(),
        "source_font_sha256": digest(EMOJI_FONT),
        "source_package": package_version("noto-fonts-emoji"),
        "source_license": EMOJI_LICENSE,
        "source_url": EMOJI_SOURCE_URL,
        "renderer": magick_version,
        "conversion": (
            "ImageMagick 7 pango rendering of the installed Noto Color Emoji bitmap font at 109 pt, "
            "trimmed, fitted and centred on a square canvas, exported as straight-alpha RGBA8888; the 64 px "
            "size is packed to LVGL LV_IMG_CF_TRUE_COLOR_ALPHA (RGB565 little-endian + 8-bit alpha) and the "
            "120 px size is quantised without dithering to at most 255 opaque colours and packed to "
            "LVGL LV_IMG_CF_INDEXED_8BIT (256-entry BGRA palette + one index per pixel)"
        ),
        "sizes": list(PICTURE_SIZES),
        "formats": {str(size): fmt for size, fmt in PICTURE_FORMATS.items()},
        "bytes_per_pixel": {"rgb565a": 3, "indexed8": 1},
        "palette_bytes": PALETTE_BYTES,
        "assets": assets,
    }
    PICTURE_PROVENANCE.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Generated {len(assets)} curriculum pictures (64px RGB565+A8, 120px 8-bit palette).")


# ---- Geography pictures -----------------------------------------------------
#
# Sources (all recorded per asset in GEOGRAPHY_PROVENANCE.json):
#   * Natural Earth 1:110m vector data (public domain), pinned to one commit of
#     the nvkelso/natural-earth-vector mirror and checked by SHA-256, for state
#     outlines, the world land base, continent and country highlights, and the
#     named ocean polygons.
#   * Noto Color Emoji (OFL-1.1) for the twelve country flags.
#   * The CC0/public-domain Commons photos fetched by scripts/fetch_geography_photos.py.
NATURAL_EARTH_COMMIT = "ca96624a56bd078437bca8184e78163e5039ad19"
NATURAL_EARTH_BASE = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{NATURAL_EARTH_COMMIT}/geojson/"
NATURAL_EARTH_LICENSE_URL = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{NATURAL_EARTH_COMMIT}/LICENSE.md"
NATURAL_EARTH_FILES = {
    "ne_110m_admin_1_states_provinces.geojson": "0067dec6a2c4f9c7a644bf7a9a46163d8d881595953326d0c67d89934190aefe",
    "ne_110m_admin_0_countries.geojson": "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f",
    "ne_110m_geography_marine_polys.geojson": "b9c3f7f557d0ff5217906adc82b66ecdac14aa7438df7e518cf6675d037bceb8",
}
NATURAL_EARTH_CACHE = ROOT / ".local" / "cache" / "natural-earth"
GEO_WEB = ROOT / "src" / "reachy_learning" / "web" / "static" / "geography"
GEO_PHOTOS = GEO_WEB / "landmark-photos.json"
GEO_OUTPUT = ROOT / "firmware" / "esp32" / "main" / "assets" / "geography"
GEO_GENERATED_C = ROOT / "firmware" / "esp32" / "main" / "generated" / "geo_assets.c"
GEO_GENERATED_H = ROOT / "firmware" / "esp32" / "main" / "generated" / "geo_assets.h"
GEO_PROVENANCE = ROOT / "firmware" / "esp32" / "assets" / "GEOGRAPHY_PROVENANCE.json"
GEO_CMAKE_BEGIN = "        # BEGIN generated geography assets (scripts/build_esp32_assets.py)"
GEO_CMAKE_END = "        # END generated geography assets"
# Board sizes (the visual panel is 448x168): outlines fit a 96 px square, world
# maps are 120x60, flags 96x72, landmark photos 120x90. The child page gets the
# same pictures at twice the size as PNG/JPEG.
STATE_BOX = 96
MAP_SIZE = (120, 60)
FLAG_SIZE = (96, 72)
PHOTO_SIZE = (120, 90)
WEB_SCALE = 2
OUTLINE_FILL = "#403078"
WORLD_LAND_FILL = "#b9c3dc"
REGION_FILL = "#ff776d"
OCEAN_NAMES = {
    "pacific": ("north pacific ocean", "south pacific ocean"),
    "atlantic": ("north atlantic ocean", "south atlantic ocean"),
    "indian-ocean": ("indian ocean",),
    "arctic-ocean": ("arctic ocean",),
    "southern-ocean": ("southern ocean",),
}
# Natural Earth files Russia entirely under Europe; the children's maps split
# it at 60 degrees east, the usual textbook boundary.
RUSSIA_SPLIT_LONGITUDE = 60.0


def natural_earth(name: str) -> dict:
    NATURAL_EARTH_CACHE.mkdir(parents=True, exist_ok=True)
    path = NATURAL_EARTH_CACHE / name
    if not path.is_file():
        print(f"fetching {name} from the pinned Natural Earth commit")
        with urllib.request.urlopen(NATURAL_EARTH_BASE + name, timeout=120) as response:
            path.write_bytes(response.read())
    if digest(path) != NATURAL_EARTH_FILES[name]:
        raise SystemExit(f"{name} does not match its pinned SHA-256; delete it from {NATURAL_EARTH_CACHE} and retry")
    return json.loads(path.read_text(encoding="utf-8"))


def rings_of(geometry: dict) -> list[list[list[float]]]:
    """Every outer/inner ring of a Polygon or MultiPolygon as lon/lat point lists."""
    if geometry["type"] == "Polygon":
        return [list(ring) for ring in geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return [list(ring) for polygon in geometry["coordinates"] for ring in polygon]
    return []


def unwrap(rings: list[list[list[float]]]) -> list[list[list[float]]]:
    """Move longitudes east of 180 (Alaska's Aleutians) to the west so a shape is contiguous."""
    lons = [point[0] for ring in rings for point in ring]
    if max(lons) - min(lons) > 180:
        return [[[lon - 360 if lon > 0 else lon, lat] for lon, lat in ring] for ring in rings]
    return rings


def svg_path(rings: list[list[list[float]]], project) -> str:
    parts: list[str] = []
    for ring in rings:
        points = [project(lon, lat) for lon, lat in ring]
        parts.append("M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in points) + " Z")
    return " ".join(parts)


def render_svg(magick: str, svg: str, width: int, height: int) -> bytes:
    """Rasterise an SVG document to straight-alpha RGBA8888 at exactly width x height."""
    rgba = subprocess.run(
        [magick, "-background", "none", "svg:-", "-resize", f"{width}x{height}!", "-depth", "8", "rgba:-"],
        input=svg.encode("utf-8"), check=True, stdout=subprocess.PIPE,
    ).stdout
    if len(rgba) != width * height * 4:
        raise SystemExit(f"Unexpected SVG raster size {len(rgba)} for {width}x{height}")
    return rgba


def alpha_of(rgba: bytes) -> bytes:
    return bytes(rgba[index + 3] for index in range(0, len(rgba), 4))


def svg_document(width: int, height: int, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">{body}</svg>'
    )


def write_png(magick: str, rgba: bytes, width: int, height: int, destination: Path) -> None:
    subprocess.run(
        [magick, "-size", f"{width}x{height}", "-depth", "8", "rgba:-", "-strip", "png32:" + str(destination)],
        input=rgba, check=True,
    )


def state_outline_svg(rings: list[list[list[float]]], box: int) -> tuple[str, int, int]:
    """An SVG of one state fitted into `box` px, trimmed to the shape's own bounds."""
    rings = unwrap(rings)
    lats = [lat for ring in rings for _, lat in ring]
    lons = [lon for ring in rings for lon, _ in ring]
    mean_lat = math.radians((max(lats) + min(lats)) / 2)
    cos_lat = math.cos(mean_lat)
    span_x = (max(lons) - min(lons)) * cos_lat
    span_y = max(lats) - min(lats)
    margin = 2
    scale = (box - 2 * margin) / max(span_x, span_y)
    width = max(8, int(math.ceil(span_x * scale)) + 2 * margin)
    height = max(8, int(math.ceil(span_y * scale)) + 2 * margin)

    def project(lon: float, lat: float) -> tuple[float, float]:
        return (margin + (lon - min(lons)) * cos_lat * scale, margin + (max(lats) - lat) * scale)

    body = f'<path d="{svg_path(rings, project)}" fill="black" fill-rule="evenodd"/>'
    return body, width, height


def world_project(width: int, height: int):
    def project(lon: float, lat: float) -> tuple[float, float]:
        return ((lon + 180.0) / 360.0 * width, (90.0 - lat) / 180.0 * height)
    return project


def clip_rect(width: int, height: int, *, west_of: float | None = None, east_of: float | None = None) -> tuple[str, str]:
    """An SVG clipPath restricting to longitudes west (or east) of a meridian; returns (defs, attribute)."""
    project = world_project(width, height)
    if west_of is not None:
        x0, x1 = 0.0, project(west_of, 0)[0]
        identifier = f"west{int(west_of)}"
    else:
        x0, x1 = project(east_of, 0)[0], float(width)
        identifier = f"east{int(east_of)}"
    defs = f'<defs><clipPath id="{identifier}"><rect x="{x0:.2f}" y="0" width="{x1 - x0:.2f}" height="{height}"/></clipPath></defs>'
    return defs, f' clip-path="url(#{identifier})"'


def world_masks(countries: dict, marine: dict, width: int, height: int) -> dict[str, str]:
    """SVG bodies (black fills) for the land base, each continent, each ocean, and each bank country."""
    project = world_project(width, height)
    features = countries["features"]
    russia = [f for f in features if f["properties"].get("ADMIN") == "Russia"]
    others = [f for f in features if f["properties"].get("ADMIN") != "Russia"]
    bodies: dict[str, str] = {}
    bodies["world"] = "".join(
        f'<path d="{svg_path(rings_of(f["geometry"]), project)}" fill="black" fill-rule="evenodd"/>' for f in features
    )
    for continent in CONTINENTS:
        name = continent.name
        parts = [
            f'<path d="{svg_path(rings_of(f["geometry"]), project)}" fill="black" fill-rule="evenodd"/>'
            for f in others if f["properties"].get("CONTINENT") == name
        ]
        if name in ("Europe", "Asia"):
            defs, attribute = clip_rect(width, height, west_of=RUSSIA_SPLIT_LONGITUDE) if name == "Europe" else clip_rect(width, height, east_of=RUSSIA_SPLIT_LONGITUDE)
            parts.insert(0, defs)
            parts.extend(
                f'<path d="{svg_path(rings_of(f["geometry"]), project)}" fill="black" fill-rule="evenodd"{attribute}/>'
                for f in russia
            )
        if not parts:
            raise SystemExit(f"No Natural Earth countries for continent {name}")
        bodies[continent.picture] = "".join(parts)
    for ocean in OCEANS:
        wanted = OCEAN_NAMES[ocean.key]
        parts = [
            f'<path d="{svg_path(rings_of(f["geometry"]), project)}" fill="black" fill-rule="evenodd"/>'
            for f in marine["features"] if str(f["properties"].get("name", "")).casefold() in wanted
        ]
        if len(parts) != len(wanted):
            raise SystemExit(f"Natural Earth marine polygons missing for {ocean.name}: {wanted}")
        bodies[ocean.picture] = "".join(parts)
    by_admin = {f["properties"].get("ADMIN"): f for f in features}
    admin_names = {"United States": "United States of America", "United Kingdom": "United Kingdom"}
    for country in COUNTRIES:
        feature = by_admin.get(admin_names.get(country.name, country.name))
        if feature is None:
            raise SystemExit(f"Natural Earth has no country named {country.name}")
        bodies[country.map_picture] = f'<path d="{svg_path(rings_of(feature["geometry"]), project)}" fill="black" fill-rule="evenodd"/>'
    return bodies


def colour_mask(alpha: bytes, fill: str) -> bytes:
    red, green, blue = int(fill[1:3], 16), int(fill[3:5], 16), int(fill[5:7], 16)
    return b"".join(bytes((red, green, blue, value)) for value in alpha)


def composite(base: bytes, overlay: bytes) -> bytes:
    """Source-over of two straight-alpha RGBA buffers of the same size."""
    out = bytearray(len(base))
    for index in range(0, len(base), 4):
        top = overlay[index + 3] / 255.0
        bottom = base[index + 3] / 255.0 * (1 - top)
        alpha = top + bottom
        for channel in range(3):
            if alpha == 0:
                out[index + channel] = 0
            else:
                out[index + channel] = int((overlay[index + channel] * top + base[index + channel] * bottom) / alpha + 0.5)
        out[index + 3] = int(alpha * 255 + 0.5)
    return bytes(out)


def build_geography(magick: str) -> None:
    check_emoji_font(magick)
    states = natural_earth("ne_110m_admin_1_states_provinces.geojson")
    countries = natural_earth("ne_110m_admin_0_countries.geojson")
    marine = natural_earth("ne_110m_geography_marine_polys.geojson")
    photos = json.loads(GEO_PHOTOS.read_text(encoding="utf-8"))
    photo_by_picture = {entry["picture"]: entry for entry in photos["assets"]}
    GEO_OUTPUT.mkdir(parents=True, exist_ok=True)
    GEO_WEB.mkdir(parents=True, exist_ok=True)
    assets: list[dict[str, object]] = []

    def record(name: str, kind: str, payload: bytes, width: int, height: int, source: str, web_file: str, **extra: object) -> None:
        destination = GEO_OUTPUT / f"{name}.bin"
        destination.write_bytes(payload)
        assets.append(
            {
                "name": name, "kind": kind, "width": width, "height": height, "source": source,
                "output": destination.relative_to(ROOT).as_posix(), "output_sha256": digest(destination),
                "bytes": destination.stat().st_size, "web_file": web_file,
                "web_sha256": digest(GEO_WEB / web_file), **extra,
            }
        )

    # State outlines: A8 masks trimmed to the shape, recoloured on the board.
    us_states = {f["properties"]["name"]: f for f in states["features"] if f["properties"].get("adm0_a3") == "USA"}
    for state in STATES:
        feature = us_states.get(state.name)
        if feature is None:
            raise SystemExit(f"Natural Earth has no state named {state.name}")
        body, width, height = state_outline_svg(rings_of(feature["geometry"]), STATE_BOX)
        alpha = alpha_of(render_svg(magick, svg_document(width, height, body), width, height))
        web_w, web_h = width * WEB_SCALE, height * WEB_SCALE
        web_rgba = colour_mask(alpha_of(render_svg(magick, svg_document(width, height, body), web_w, web_h)), OUTLINE_FILL)
        write_png(magick, web_rgba, web_w, web_h, GEO_WEB / f"{state.picture}.png")
        record(state.picture, "mask", alpha, width, height, "natural_earth", f"{state.picture}.png", subject=state.name)

    # World maps: one land base plus a highlight mask per continent, ocean, and country.
    map_w, map_h = MAP_SIZE
    bodies = world_masks(countries, marine, map_w, map_h)
    world_alpha = alpha_of(render_svg(magick, svg_document(map_w, map_h, bodies["world"]), map_w, map_h))
    world_web = colour_mask(alpha_of(render_svg(magick, svg_document(map_w, map_h, bodies["world"]), map_w * WEB_SCALE, map_h * WEB_SCALE)), WORLD_LAND_FILL)
    write_png(magick, world_web, map_w * WEB_SCALE, map_h * WEB_SCALE, GEO_WEB / "map-world.png")
    record("map-world", "mask", world_alpha, map_w, map_h, "natural_earth", "map-world.png", subject="world land")
    for name, body in bodies.items():
        if name == "world":
            continue
        alpha = alpha_of(render_svg(magick, svg_document(map_w, map_h, body), map_w, map_h))
        overlay_web = colour_mask(alpha_of(render_svg(magick, svg_document(map_w, map_h, body), map_w * WEB_SCALE, map_h * WEB_SCALE)), REGION_FILL)
        write_png(magick, composite(world_web, overlay_web), map_w * WEB_SCALE, map_h * WEB_SCALE, GEO_WEB / f"{name}.png")
        record(name, "map", alpha, map_w, map_h, "natural_earth", f"{name}.png", subject=name.removeprefix("map-"))

    # Flags from the emoji font, as palette images with alpha.
    flag_w, flag_h = FLAG_SIZE
    for country in COUNTRIES:
        rgba = quantize(magick, emoji_args(country.flag_emoji, flag_w, flag_h), flag_w, flag_h)
        web_rgba = render_emoji_sized(magick, country.flag_emoji, flag_w * WEB_SCALE, flag_h * WEB_SCALE)
        write_png(magick, web_rgba, flag_w * WEB_SCALE, flag_h * WEB_SCALE, GEO_WEB / f"{country.flag_picture}.png")
        record(
            country.flag_picture, "image", rgba_to_indexed8(rgba), flag_w, flag_h, "noto_color_emoji",
            f"{country.flag_picture}.png", subject=country.name, emoji=country.flag_emoji,
            codepoints=[f"U+{ord(char):04X}" for char in country.flag_emoji],
        )

    # Landmark photos: centre-cropped palette images (opaque).
    photo_w, photo_h = PHOTO_SIZE
    for country in COUNTRIES:
        entry = photo_by_picture.get(country.landmark_picture)
        if entry is None:
            raise SystemExit(f"landmark-photos.json has no entry for {country.landmark_picture}; run scripts/fetch_geography_photos.py")
        source = GEO_WEB / entry["file"]
        if digest(source) != entry["sha256"]:
            raise SystemExit(f"{entry['file']} does not match landmark-photos.json")
        rgba = quantize(
            magick,
            [str(source), "-resize", f"{photo_w}x{photo_h}^", "-gravity", "center", "-extent", f"{photo_w}x{photo_h}", "-alpha", "off", "-alpha", "opaque"],
            photo_w, photo_h,
        )
        record(
            country.landmark_picture, "image", rgba_to_indexed8(rgba), photo_w, photo_h, "wikimedia_commons",
            entry["file"], subject=country.landmark, commons_title=entry["title"], commons_page=entry["page_url"],
            license=entry["license_short"], artist=entry["artist"],
        )

    write_geography_c(assets)
    write_geography_embed_list(assets)
    manifest = {
        "sources": {
            "natural_earth": {
                "name": "Natural Earth 1:110m cultural and physical vectors",
                "license": "Public domain",
                "license_url": NATURAL_EARTH_LICENSE_URL,
                "source_url": "https://www.naturalearthdata.com/",
                "mirror": f"https://github.com/nvkelso/natural-earth-vector/tree/{NATURAL_EARTH_COMMIT}/geojson",
                "commit": NATURAL_EARTH_COMMIT,
                "files": {name: {"url": NATURAL_EARTH_BASE + name, "sha256": sha} for name, sha in NATURAL_EARTH_FILES.items()},
                "modifications": (
                    "Polygons projected with plate carree (world maps, 120x60 on the board and 360x180 on the child page) or an "
                    "equirectangular fit around each state (cosine-of-latitude x scale, fitted into a 96 px box and trimmed), "
                    "rasterised by ImageMagick 7 with librsvg and stored as 8-bit alpha masks recoloured on the board; Russia is "
                    "split between Europe and Asia at 60 degrees east; Aleutian islands east of 180 are unwrapped westward."
                ),
            },
            "noto_color_emoji": {
                "source_font": EMOJI_FONT.as_posix(), "source_font_sha256": digest(EMOJI_FONT),
                "source_package": package_version("noto-fonts-emoji"), "license": EMOJI_LICENSE, "source_url": EMOJI_SOURCE_URL,
                "modifications": "Regional-indicator flag emoji rendered by pango at 109 pt, fitted to 96x72 (board, palette image) and 192x144 (child page PNG).",
            },
            "wikimedia_commons": {
                "manifest": GEO_PHOTOS.relative_to(ROOT).as_posix(),
                "license_policy": photos["license_policy"],
                "modifications": f"Child-page JPEG as described in the photo manifest; board image centre-cropped to {photo_w}x{photo_h} and quantised without dithering to at most 255 colours as an LVGL 8-bit palette image.",
            },
        },
        "formats": {
            "mask": "LV_IMG_CF_ALPHA_8BIT, one alpha byte per pixel, recoloured on the board",
            "map": "LV_IMG_CF_ALPHA_8BIT highlight drawn over the map-world base mask",
            "image": "LV_IMG_CF_INDEXED_8BIT: 256-entry BGRA palette then one index per pixel",
        },
        "renderer": subprocess.run([magick, "-version"], capture_output=True, text=True, check=False).stdout.splitlines()[0],
        "assets": assets,
    }
    GEO_PROVENANCE.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    total = sum(int(asset["bytes"]) for asset in assets)
    print(f"Generated {len(assets)} geography pictures ({total} bytes embedded).")


def render_emoji_sized(magick: str, emoji: str, width: int, height: int) -> bytes:
    rgba = subprocess.run([magick, *emoji_args(emoji, width, height), "-depth", "8", "rgba:-"], check=True, stdout=subprocess.PIPE).stdout
    if len(rgba) != width * height * 4:
        raise SystemExit(f"Unexpected raster size for {emoji!r} at {width}x{height}")
    return rgba


def geo_symbol(name: str) -> str:
    return "_binary_" + name.replace("-", "_") + "_bin"


def write_geography_c(assets: list[dict[str, object]]) -> None:
    lines = [
        "/* Generated by scripts/build_esp32_assets.py; do not edit. */",
        '#include "geo_assets.h"',
        "",
        "#include <string.h>",
        "",
    ]
    for asset in assets:
        symbol = geo_symbol(str(asset["name"]))
        width, height = int(asset["width"]), int(asset["height"])
        if asset["kind"] == "image":
            color_format, data_size = "LV_IMG_CF_INDEXED_8BIT", PALETTE_BYTES + width * height
        else:
            color_format, data_size = "LV_IMG_CF_ALPHA_8BIT", width * height
        lines.extend(
            [
                f"extern const unsigned char {symbol}_start[] asm(\"{symbol}_start\");",
                f"static const lv_img_dsc_t geo_{symbol} = {{",
                f"    .header = {{.cf = {color_format}, .always_zero = 0, .w = {width}, .h = {height}}},",
                f"    .data_size = {data_size},",
                f"    .data = {symbol}_start,",
                "};",
                "",
            ]
        )
    lines.append("static const rlb_geo_picture_t PICTURES[] = {")
    for asset in assets:
        kind = {"mask": "RLB_GEO_MASK", "map": "RLB_GEO_MAP", "image": "RLB_GEO_IMAGE"}[str(asset["kind"])]
        base = "&geo__binary_map_world_bin" if asset["kind"] == "map" else "NULL"
        lines.append(f'    {{"{asset["name"]}", {kind}, &geo_{geo_symbol(str(asset["name"]))}, {base}}},')
    lines.extend(
        [
            "};",
            "",
            "#define GEO_PICTURE_COUNT (sizeof(PICTURES) / sizeof(PICTURES[0]))",
            "",
            "const rlb_geo_picture_t *rlb_geo_picture(const char *name)",
            "{",
            "    if (name == NULL) {",
            "        return NULL;",
            "    }",
            "    for (size_t index = 0; index < GEO_PICTURE_COUNT; ++index) {",
            "        if (strcmp(PICTURES[index].name, name) == 0) {",
            "            return &PICTURES[index];",
            "        }",
            "    }",
            "    return NULL;",
            "}",
            "",
            "size_t rlb_geo_picture_count(void)",
            "{",
            "    return GEO_PICTURE_COUNT;",
            "}",
            "",
            "const char *rlb_geo_picture_name(size_t index)",
            "{",
            "    return index < GEO_PICTURE_COUNT ? PICTURES[index].name : NULL;",
            "}",
            "",
        ]
    )
    GEO_GENERATED_C.write_text("\n".join(lines), encoding="utf-8")
    GEO_GENERATED_H.write_text(
        "\n".join(
            [
                "/* Generated by scripts/build_esp32_assets.py; do not edit. */",
                "#pragma once",
                "",
                "#include <stddef.h>",
                "",
                '#include "lvgl.h"',
                "",
                "typedef enum {",
                "    RLB_GEO_MASK,   /* A8 outline recoloured on the board */",
                "    RLB_GEO_MAP,    /* A8 highlight drawn over the world base mask */",
                "    RLB_GEO_IMAGE,  /* 8-bit palette image with alpha */",
                "} rlb_geo_kind_t;",
                "",
                "typedef struct {",
                "    const char *name;",
                "    rlb_geo_kind_t kind;",
                "    const lv_img_dsc_t *image;",
                "    const lv_img_dsc_t *base;  /* the world land mask for RLB_GEO_MAP, else NULL */",
                "} rlb_geo_picture_t;",
                "",
                "/* Geography picture for a protocol picture name (\"state-texas\", \"flag-japan\", \"map-africa\"), or NULL. */",
                "const rlb_geo_picture_t *rlb_geo_picture(const char *name);",
                "size_t rlb_geo_picture_count(void);",
                "const char *rlb_geo_picture_name(size_t index);",
                "",
            ]
        ),
        encoding="utf-8",
    )


def write_geography_embed_list(assets: list[dict[str, object]]) -> None:
    text = PICTURE_CMAKE.read_text(encoding="utf-8")
    if GEO_CMAKE_BEGIN not in text or GEO_CMAKE_END not in text:
        raise SystemExit(f"{PICTURE_CMAKE} is missing the generated geography markers")
    head, _, rest = text.partition(GEO_CMAKE_BEGIN)
    _, _, tail = rest.partition(GEO_CMAKE_END)
    lines = [f'        "assets/geography/{asset["name"]}.bin"' for asset in assets]
    PICTURE_CMAKE.write_text(head + GEO_CMAKE_BEGIN + "\n" + "\n".join(lines) + "\n" + GEO_CMAKE_END + tail, encoding="utf-8")


def main() -> None:
    magick = shutil.which("magick")
    if magick is None:
        raise SystemExit("ImageMagick 7 (`magick`) is required for asset conversion")
    build_pictures(magick)
    build_geography(magick)
    source_manifest = json.loads((SOURCE / "provenance.json").read_text(encoding="utf-8"))
    expected = {entry["file"] for entry in source_manifest["assets"]}
    actual = {path.name for path in SOURCE.glob("letter-*.png")}
    if expected != actual or len(actual) != 26:
        raise SystemExit("ASL source files do not match their provenance manifest")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    GENERATED_C.parent.mkdir(parents=True, exist_ok=True)
    PROVENANCE.parent.mkdir(parents=True, exist_ok=True)
    inputs: list[dict[str, str]] = []
    for letter in string.ascii_lowercase:
        source = SOURCE / f"letter-{letter}.png"
        destination = OUTPUT / f"{letter}.a8"
        result = subprocess.run(
            [
                magick, str(source), "-background", "none", "-resize", "125x150",
                "-gravity", "center", "-extent", f"{WIDTH}x{HEIGHT}",
                "-alpha", "extract", "-depth", "8", "gray:-",
            ],
            check=True,
            stdout=subprocess.PIPE,
        ).stdout
        if len(result) != WIDTH * HEIGHT:
            raise SystemExit(f"Unexpected converted size for {source.name}")
        destination.write_bytes(result)
        inputs.append(
            {
                "letter": letter.upper(),
                "source": source.relative_to(ROOT).as_posix(),
                "source_sha256": digest(source),
                "output": destination.relative_to(ROOT).as_posix(),
                "output_sha256": digest(destination),
            }
        )

    lines = [
        "/* Generated by scripts/build_esp32_assets.py; do not edit. */",
        '#include "asl_assets.h"',
        "",
    ]
    for letter in string.ascii_lowercase:
        symbol = f"_binary_{letter}_a8"
        lines.extend(
            [
                f"extern const unsigned char {symbol}_start[] asm(\"{symbol}_start\");",
                f"static const lv_img_dsc_t image_{letter} = {{",
                f"    .header = {{.cf = LV_IMG_CF_ALPHA_8BIT, .w = {WIDTH}, .h = {HEIGHT}}},",
                f"    .data_size = {WIDTH * HEIGHT},",
                f"    .data = {symbol}_start,",
                "};",
                "",
            ]
        )
    lines.extend(
        [
            "const lv_img_dsc_t *rlb_asl_asset(char lowercase_letter)",
            "{",
            "    switch (lowercase_letter) {",
        ]
    )
    for letter in string.ascii_lowercase:
        lines.append(f"    case '{letter}': return &image_{letter};")
    lines.extend(["    default: return NULL;", "    }", "}", ""])
    GENERATED_C.write_text("\n".join(lines), encoding="utf-8")

    output_manifest = {
        "source_provenance": "src/reachy_learning/web/static/asl/provenance.json",
        "source_license": source_manifest["license"],
        "source_url": source_manifest["source_url"],
        "conversion": (
            "ImageMagick 7: fit within 125x150, center on 135x160, "
            "extract 8-bit alpha for LVGL LV_IMG_CF_ALPHA_8BIT"
        ),
        "dimensions": {"width": WIDTH, "height": HEIGHT, "bytes_per_asset": WIDTH * HEIGHT},
        "assets": inputs,
    }
    PROVENANCE.write_text(json.dumps(output_manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {len(inputs)} bounded ASL assets ({WIDTH}x{HEIGHT}, alpha8).")


if __name__ == "__main__":
    main()
