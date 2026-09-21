# Reachy Learning ESP32-S3 display

This is the native LVGL protocol-v1 client for the confirmed Waveshare
`ESP32-S3-Touch-LCD-4` V4.0 (SKU 28154). It targets ESP-IDF 5.5.5,
`waveshare/esp32_s3_touch_lcd_4` 3.0.0, LVGL 8.4.0, and
`espressif/esp_websocket_client` 1.5.0. `dependencies.lock` pins every resolved
managed component.

The firmware contains no Wi-Fi or gateway credential. USB provisioning stores
the local Wi-Fi configuration, random client ID, device bearer secret, gateway
address, runtime touch/display-only mode, and pinned local CA in NVS. Holding
BOOT for two seconds during startup enters the deliberate setup/reset path.
The device never stores learner history or answer data.

## Learner-facing wording

The string tables at the top of `main/rlb_ui.c` (`KIND_TITLES`, `ACTION_LABELS`,
`LIFECYCLE_STATUS`, `LESSON_LABELS`, `OVERLAY_TITLES`, `OVERLAY_DETAILS`) mirror
the canonical labels in `src/reachy_learning/display/labels.py` in protocol
enum order; `tests/test_display_labels.py` parses this file and fails on any
drift, so change the Python module first. Buttons are 214×54 px in Montserrat
20 (two per row, at most two rows), which fits every label of up to 24
characters without wrapping; a lesson-choice screen with five lessons uses
three 144×54 px buttons per row in Montserrat 16 instead. Connection, setup,
and error overlays use the
same child-safe title/detail pairs as the laptop emulator, with a short
diagnostic code (for example `Code N01`) appended on the board; codes never
carry payloads or identifiers. The overlay card leaves the action row
reachable, so enabled controls still work while a paused/stopped card shows.

## Reproducible build

The approved local toolchain lives outside Git. From the repository root:

```bash
idf_python_dir="$(dirname "$(uv python find 3.12)")"
export PATH="$idf_python_dir:$PATH"
export IDF_TOOLS_PATH="$PWD/.local/toolchains/esp-idf-tools-v5.5.5"
. "$PWD/.local/toolchains/esp-idf-v5.5.5/export.sh"
python scripts/build_esp32_assets.py
idf.py -C firmware/esp32 set-target esp32s3
idf.py -C firmware/esp32 build
python scripts/flash_esp32.py
```

The geography build (2026-09-06) produced a 3,824,736-byte application image
against the 8 MiB (8,388,608-byte) factory partition (about 46% used,
4,563,872 bytes free) and a 207,776-byte component-test image. It is smaller
than the bigger-banks build before it (4,269,600 bytes, 51%) even though it
adds 99 geography pictures (727 KiB): the 120 px curriculum pictures are now
8-bit palette images with alpha (`LV_IMG_CF_INDEXED_8BIT`, 15,424 bytes each
instead of 43,200), which LVGL draws line by line at 1:1. The 64 px pictures
stay RGB565+A8 because the compact counting grid zooms them and LVGL cannot
transform a palette image. Earlier builds: pictures 2,324,976 bytes,
wording parity 1,782,528 bytes.

The asset generator requires ImageMagick 7 (with pango and librsvg) and the
locally installed Noto Color Emoji font. It verifies the 26 approved ASL source files
against their provenance manifest before producing fixed 135×160 alpha masks
(`firmware/esp32/assets/ASL_PROVENANCE.json`), and rasterises the 43 curriculum
pictures — three counting sets, the 26 letter example words, and every reviewed
CVC word — at 64 px and 120 px as RGB565 plus 8-bit alpha
(`firmware/esp32/assets/PICTURE_PROVENANCE.json` records the font package,
licence, SHA-256 hashes, and renderer). It also rewrites the picture block of
`main/CMakeLists.txt` between its `# BEGIN/# END generated picture assets`
markers, so adding a picture to `PICTURES` is the only edit needed.

The geography pictures come from three recorded sources
(`firmware/esp32/assets/GEOGRAPHY_PROVENANCE.json`): the fifty state
outlines, the world land base, and the continent, ocean, and country
highlights are rendered from public-domain Natural Earth 1:110m GeoJSON
pinned to one commit and checked by SHA-256 (fetched once into the ignored
`.local/cache/natural-earth/` on the laptop); the twelve flags come from the
Noto Color Emoji font; the twelve landmark photos are the CC0/public-domain
Wikimedia Commons files fetched and licence-checked by
`scripts/fetch_geography_photos.py` into
`src/reachy_learning/web/static/geography/`. Outlines and maps are 8-bit
alpha masks recoloured on the board (a highlight mask is drawn over the
`map-world` base); flags (96×72) and photos (120×90) are palette images.
The generator writes `main/generated/geo_assets.c` and the geography block of
`main/CMakeLists.txt`. No asset is downloaded at build or run time by the
board or the Pi.

## Curriculum pictures and layouts

`main/rlb_ui.c` renders each `visual_kind` the way the child page does:
`objects` as a grid of real pictures (five per row; 1 to 10 as two rows of
64 px pictures and 11 to 15 as three rows drawn at 40 px with `lv_img_set_zoom`,
which is why counting stops at fifteen — a fourth row does not fit the
448×168 visual panel), `choice` as two large number cards or three narrower
ones for "which is the smallest", `sequence` as the shown pattern terms
followed by a question mark, `equation` as big glyphs with the
operator, `number` as one giant glyph, `letter` as a letter card,
`letter_sound` as the letter card plus the example picture, `picture_word` as
picture plus word, `cvc_word` as picture plus blanks, `picture_choice` as a
geography picture beside two or three choice cards (labels, never buttons:
the board sends no answer), and `place_picture` as a flag or outline beside
the place name. `rlb_picture_asset`
maps the emoji string from the frame to the embedded asset (a trailing
variation selector is ignored) and `rlb_picture_for_word` maps the phonics
example word; there is no protocol change. When a picture is missing the
previous dot grid and ASCII clue remain as fallbacks, and every control stays
214×54 px. `tests/test_display_labels.py` fails if the curriculum can emit an
emoji without a firmware asset.

The component-test image builds with:

```bash
idf.py -C firmware/esp32/test_apps/protocol set-target esp32s3
idf.py -C firmware/esp32/test_apps/protocol build
```

## Local identity and provisioning

Run `python scripts/setup_device_gateway.py` once. It prompts only for the
laptop's explicit RFC1918 address (or RFC6598 address for a temporary guest
network test) and creates a local CA, IP-bound server
certificate, random non-identifying client ID, random token, and server-side
token hash under mode-600 `.local/device-secrets/`. No token is placed in a URL.

After flashing, the unconfigured display waits at **USB setup**. Run:

```bash
python scripts/provision_esp32.py
```

The script discovers exactly one Espressif `/dev/serial/by-id/` target and
refuses zero or multiple devices. SSID and password prompts are hidden; secrets
are neither arguments nor output. It opens the port without the DTR/RTS
pattern that resets an ESP32-S3, and `--wait-setup` keeps the port open until
the firmware itself reports setup mode. To reprovision a configured board,
run `python scripts/provision_esp32.py --wait-setup`, answer the prompts, then
press RESET and, within half a second, hold BOOT for about three seconds
(holding BOOT while pressing RESET selects the chip's download mode instead).
To erase only provisioning, use `--reset --wait-setup` and type `RESET`.

## Recovery

Factory recovery requires the ignored full-flash image and its `.sha256`
sidecar. Activate the pinned ESP-IDF environment, then run:

```bash
python scripts/restore_factory_esp32.py \
  .local/device-artifacts/factory-backup-20260831/factory-full-16mb.bin
```

The restore tool refuses a non-16-MiB image, a digest mismatch, or an ambiguous
serial target, and requires typing `RESTORE`. It writes the complete image and
then verifies it against the device. Reflash this application with
`python scripts/flash_esp32.py`.
