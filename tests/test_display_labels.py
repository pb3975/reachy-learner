"""Every learner-facing surface must show the same canonical labels.

The firmware is parsed as text (its string tables and enums), never executed.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.display import labels
from reachy_learning.display.labels import (
    ACTION_LABELS,
    FRAME_KIND_TITLES,
    LESSON_LABELS,
    LIFECYCLE_STATUS,
    MAX_LABEL_LENGTH,
    OVERLAY_MESSAGES,
    SEGMENT_LABELS,
    label_catalog,
    validate_labels,
)
from reachy_learning.display.protocol import DeviceAction, DeviceLifecycle, FrameKind, LESSON_IDS
from reachy_learning.progress.models import LESSON_TYPES
from reachy_learning.web.app import create_app


ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "firmware" / "esp32" / "main"
STATIC = ROOT / "src" / "reachy_learning" / "web" / "static"
TEMPLATES = ROOT / "src" / "reachy_learning" / "web" / "templates"
DOCS = ROOT / "docs"

_STRING = r'"((?:[^"\\]|\\.)*)"'


def c_string_table(source: str, name: str) -> list[str]:
    match = re.search(rf"static const char \*const {name}\[\] = \{{(.*?)\}};", source, re.S)
    assert match, f"{name} table is missing from the firmware"
    return re.findall(_STRING, match.group(1))


def c_enum(source: str, name: str) -> list[str]:
    match = re.search(rf"typedef enum \{{([^}}]*)\}} {name};", source, re.S)
    assert match, f"{name} enum is missing"
    return [
        line.strip().rstrip(",").split("=")[0].strip()
        for line in match.group(1).splitlines()
        if line.strip() and not line.strip().startswith(("/*", "*"))
    ]


def js_default_labels(path: Path) -> dict:
    match = re.search(r"const DEFAULT_LABELS = (\{.*?\n\});", path.read_text(encoding="utf-8"), re.S)
    assert match, f"{path.name} has no DEFAULT_LABELS literal"
    return json.loads(match.group(1))


def html_button_text(markup: str, element_id: str) -> str:
    match = re.search(rf'<button id="{element_id}"[^>]*>(.*?)</button>', markup, re.S)
    assert match, f"button #{element_id} is missing"
    text = re.sub(r"<[^>]+>", "", match.group(1))
    return re.sub(r"^[^A-Za-z]+", "", text.strip()).strip()


def test_labels_are_bounded_complete_and_safe() -> None:
    validate_labels()
    for table in (ACTION_LABELS, LESSON_LABELS, SEGMENT_LABELS, FRAME_KIND_TITLES, LIFECYCLE_STATUS):
        for value in table.values():
            assert 1 <= len(value) <= MAX_LABEL_LENGTH
            assert "<" not in value and "://" not in value
    assert ACTION_LABELS[DeviceAction.CONTINUE] == "Ready"
    assert ACTION_LABELS[DeviceAction.REPEAT] == "Hear it again"
    assert ACTION_LABELS[DeviceAction.CONFIRM_ASL] == "I made the sign"
    catalog = label_catalog()
    assert set(catalog) == {"max_label_length", "actions", "lessons", "segments", "frame_kinds", "lifecycles", "overlays"}
    assert catalog["actions"]["continue"] == "Ready"
    json.dumps(catalog)


def test_label_module_rejects_unsafe_or_long_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(labels.ACTION_LABELS, DeviceAction.STOP, "x" * (MAX_LABEL_LENGTH + 1))
    with pytest.raises(ValueError, match="exceeds"):
        validate_labels()
    monkeypatch.setitem(labels.ACTION_LABELS, DeviceAction.STOP, "<b>Stop</b>")
    with pytest.raises(ValueError, match="unsafe"):
        validate_labels()


def test_firmware_enum_order_matches_protocol_enums() -> None:
    header = (FIRMWARE / "rlb_protocol.h").read_text(encoding="utf-8")
    assert c_enum(header, "rlb_frame_kind_t") == [f"RLB_FRAME_{kind.name}" for kind in FrameKind]
    assert c_enum(header, "rlb_lifecycle_t") == [f"RLB_LIFECYCLE_{item.name}" for item in DeviceLifecycle]
    assert c_enum(header, "rlb_action_t") == [f"RLB_ACTION_{action.name}" for action in DeviceAction]
    ui_header = (FIRMWARE / "rlb_ui.h").read_text(encoding="utf-8")
    assert c_enum(ui_header, "rlb_ui_overlay_t") == [f"RLB_UI_OVERLAY_{key.upper()}" for key in OVERLAY_MESSAGES]


def test_firmware_string_tables_match_canonical_labels() -> None:
    source = (FIRMWARE / "rlb_ui.c").read_text(encoding="utf-8")
    assert c_string_table(source, "KIND_TITLES") == [FRAME_KIND_TITLES[kind] for kind in FrameKind]
    assert c_string_table(source, "ACTION_LABELS") == [ACTION_LABELS[action] for action in DeviceAction]
    assert c_string_table(source, "LIFECYCLE_STATUS") == [LIFECYCLE_STATUS[item] for item in DeviceLifecycle]
    lesson_ids = c_string_table(source, "LESSON_IDS")
    assert lesson_ids == list(LESSON_TYPES) == list(LESSON_IDS) == list(LESSON_LABELS)
    protocol = (FIRMWARE / "rlb_protocol.c").read_text(encoding="utf-8")
    assert c_string_table(protocol, "LESSON_NAMES") == lesson_ids
    assert "#define RLB_MAX_LESSONS 5" in (FIRMWARE / "rlb_protocol.h").read_text(encoding="utf-8")
    assert c_string_table(source, "LESSON_LABELS") == [LESSON_LABELS[lesson] for lesson in lesson_ids]
    assert c_string_table(source, "OVERLAY_TITLES") == [title for title, _ in OVERLAY_MESSAGES.values()]
    assert c_string_table(source, "OVERLAY_DETAILS") == [detail for _, detail in OVERLAY_MESSAGES.values()]
    provisioning = (FIRMWARE / "rlb_provisioning.c").read_text(encoding="utf-8")
    setup_title, setup_detail = OVERLAY_MESSAGES["setup"]
    assert f'status_callback("{setup_title}", "{setup_detail}");' in provisioning
    # Firmware surfaces never fall back to the old, mismatched wording.
    for stale in ("Say again", "I made it", '"Continue"', "Ready to continue", "Display-only mode"):
        assert stale not in source


def test_firmware_controls_meet_touch_minimum_and_fit_the_panel() -> None:
    source = (FIRMWARE / "rlb_ui.c").read_text(encoding="utf-8")
    width = int(re.search(r"#define RLB_BUTTON_WIDTH (\d+)", source).group(1))
    height = int(re.search(r"#define RLB_BUTTON_HEIGHT (\d+)", source).group(1))
    assert width >= 104 and height >= 54
    panel = re.search(r"lv_obj_set_size\(action_panel, (\d+), (\d+)\);", source)
    panel_width, panel_height = int(panel.group(1)), int(panel.group(2))
    pad = int(re.search(r"lv_obj_set_style_pad_all\(action_panel, (\d+), 0\);", source).group(1))
    gap = int(re.search(r"lv_obj_set_style_pad_column\(action_panel, (\d+), 0\);", source).group(1))
    row_gap = int(re.search(r"lv_obj_set_style_pad_row\(action_panel, (\d+), 0\);", source).group(1))
    # Four simultaneous actions (repeat, skip, hint/confirm, stop) fit as two rows of two.
    assert 2 * width + gap <= panel_width - 2 * pad
    assert 2 * height + row_gap <= panel_height - 2 * pad
    add_button = re.search(r"static void add_button\(.*?\n\}\n", source, re.S).group(0)
    assert "lv_font_montserrat_20" in add_button
    add_button_sized = re.search(r"static void add_button_sized\([^;]*?\)\n\{.*?\n\}\n", source, re.S).group(0)
    assert "LV_LABEL_LONG_CLIP" in add_button_sized
    # Every action label and lesson label stays within the fixed button width at 20 px Montserrat.
    widest = max(len(value) for value in list(ACTION_LABELS.values()) + list(LESSON_LABELS.values()))
    assert widest * 12 <= width
    # Five lesson choices use three narrower buttons per row (16 px Montserrat, ~9 px per glyph)
    # that still meet the touch minimum and fit the panel.
    narrow = int(re.search(r"#define RLB_BUTTON_WIDTH_NARROW (\d+)", source).group(1))
    assert narrow >= 104 and 3 * narrow + 2 * gap <= panel_width - 2 * pad
    assert max(len(value) for value in LESSON_LABELS.values()) * 9 <= narrow
    assert "lv_font_montserrat_16" in source and "CONFIG_LV_FONT_MONTSERRAT_16=y" in (ROOT / "firmware" / "esp32" / "sdkconfig.defaults").read_text(encoding="utf-8")


def test_emulator_and_child_defaults_match_the_catalog() -> None:
    catalog = label_catalog()
    assert js_default_labels(STATIC / "emulator.js") == catalog
    assert js_default_labels(STATIC / "child.js") == catalog
    emulator = (STATIC / "emulator.js").read_text(encoding="utf-8")
    assert "labels.actions[action]" in emulator and "labels.lessons[lesson]" in emulator
    assert "configuration.labels" in emulator
    child = (STATIC / "child.js").read_text(encoding="utf-8")
    assert "applyLabels(configuration.labels)" in child
    for stale in ("Ready to continue", "Adventure review", "ASL alphabet", '"Choose lesson"'):
        assert stale not in emulator and stale not in child


def test_child_page_markup_matches_the_catalog() -> None:
    markup = (TEMPLATES / "child.html").read_text(encoding="utf-8")
    assert html_button_text(markup, "continue") == ACTION_LABELS[DeviceAction.CONTINUE]
    assert html_button_text(markup, "asl-confirm") == ACTION_LABELS[DeviceAction.CONFIRM_ASL]
    assert html_button_text(markup, "hint") == ACTION_LABELS[DeviceAction.HINT]
    assert html_button_text(markup, "skip") == ACTION_LABELS[DeviceAction.SKIP]
    assert html_button_text(markup, "repeat") == ACTION_LABELS[DeviceAction.REPEAT]
    for lesson, label in LESSON_LABELS.items():
        choice = re.search(rf'data-start-lesson="{lesson}">(.*?)</button>', markup, re.S)
        assert choice, lesson
        assert re.search(r"<strong>(.*?)</strong>", choice.group(1)).group(1) == label
    assert "tap Ready" in markup
    emulator = (TEMPLATES / "emulator.html").read_text(encoding="utf-8")
    assert f'id="lifecycle-status">{LIFECYCLE_STATUS[DeviceLifecycle.IDLE]}<' in emulator
    assert f'id="device-kind" class="device-kind">{FRAME_KIND_TITLES[FrameKind.LESSON_CHOICE]}<' in emulator
    title, detail = OVERLAY_MESSAGES["connecting"]
    assert f'id="overlay-title">{title}<' in emulator and f'id="overlay-detail">{detail}<' in emulator


def test_protocol_document_lists_the_canonical_labels() -> None:
    document = (DOCS / "device-protocol.md").read_text(encoding="utf-8")
    rows = set(re.findall(r"^\| `([a-z_]+)` \| ([^|]+?) \|", document, re.M))
    for action, label in ACTION_LABELS.items():
        assert (action.value, label) in rows, f"docs drift for {action.value}"
    for lesson, label in LESSON_LABELS.items():
        assert (lesson, label) in rows, f"docs drift for {lesson}"
    for kind, title in FRAME_KIND_TITLES.items():
        assert (kind.value, title) in rows, f"docs drift for {kind.value}"
    for lifecycle, status in LIFECYCLE_STATUS.items():
        assert (lifecycle.value, status) in rows, f"docs drift for {lifecycle.value}"
    for key, (title, detail) in OVERLAY_MESSAGES.items():
        assert (key, f"{title} — {detail}") in rows, f"docs drift for overlay {key}"
    assert "at most 24 characters" in document


def finish_presentation(client: TestClient, state: dict) -> dict:
    revision = state["presentation"]["active"]["revision"]
    for action in ("start", "complete"):
        response = client.post(
            "/api/presentation/ack?developer=true",
            json={"revision": revision, "action": action, "client_id": "label-test-browser"},
        ).json()
    return response


def test_api_serves_the_catalog_and_spoken_prompts_match_the_button(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "labels.db", display_adapter="emulator"))
    with TestClient(app) as client:
        catalog = label_catalog()
        assert client.get("/api/child/config").json()["labels"] == catalog
        assert client.get("/api/device/config").json()["labels"] == catalog
        started = client.post(
            "/api/session/start?developer=true",
            json={"learner": "labels", "lesson_type": "mixed"},
        ).json()
        assert started["state"] == "SEGMENT_TRANSITION"
        spoken = started["lesson_event"]["spoken_text"]
        assert f"Tap {ACTION_LABELS[DeviceAction.CONTINUE]}" in spoken
        frame = client.get("/api/device/frame").json()["frame"]
        assert frame["kind"] == "segment_transition"
        finish_presentation(client, started)
        frame = client.get("/api/device/frame").json()["frame"]
        assert "continue" in frame["actions"]
        assert frame["progress"]["label"] == SEGMENT_LABELS["math"]
        # Lesson-choice actions carry only the lesson IDs; labels come from the catalog.
        stopped = client.post("/api/session/stop?developer=true").json()
        finish_presentation(client, stopped)
        summary = client.get("/api/device/frame").json()["frame"]
        assert summary["kind"] == "session_summary" and "choose_lesson" in summary["actions"]
        assert summary["available_lessons"] and set(summary["available_lessons"]) <= set(LESSON_LABELS)


# ---- curriculum pictures on the ESP32 ------------------------------------------


def curriculum_emoji() -> set[str]:
    """Every emoji a math or phonics question can put in its visual, without variation selectors."""
    from reachy_learning.curriculum.math.questions import MathQuestionGenerator
    from reachy_learning.curriculum.phonics.questions import _LETTERS, _WORDS, PhonicsQuestionGenerator

    found: set[str] = set()
    for generator in (MathQuestionGenerator(seed=11), PhonicsQuestionGenerator(seed=11)):
        for _ in range(60):
            visual = generator.next_question().visual or {}
            if visual.get("emoji"):
                found.add(str(visual["emoji"]))
    found.update(item.emoji for item in _LETTERS)
    found.update(item.emoji for item in _WORDS)
    return {emoji.replace("️", "") for emoji in found}


def test_every_curriculum_emoji_has_a_firmware_picture_asset() -> None:
    manifest = json.loads((ROOT / "firmware" / "esp32" / "assets" / "PICTURE_PROVENANCE.json").read_text(encoding="utf-8"))
    assert manifest["source_license"].startswith("SIL Open Font License")
    assert re.fullmatch(r"[0-9a-f]{64}", manifest["source_font_sha256"])
    assert manifest["sizes"] == [64, 120]
    # The zoomed 64 px pictures stay true colour; the 1:1 120 px pictures are
    # 8-bit palette images, a third of the size, so the whole image fits the cap.
    assert manifest["formats"] == {"64": "rgb565a", "120": "indexed8"}
    assert manifest["bytes_per_pixel"] == {"rgb565a": 3, "indexed8": 1} and manifest["palette_bytes"] == 1024
    assets = manifest["assets"]
    by_emoji: dict[str, set[int]] = {}
    for asset in assets:
        emoji = str(asset["emoji"]).replace("️", "")
        by_emoji.setdefault(emoji, set()).add(int(asset["size"]))
        path = ROOT / asset["output"]
        assert path.is_file(), asset["output"]
        size = int(asset["size"])
        expected_bytes = size * size * 3 if asset["format"] == "rgb565a" else 1024 + size * size
        assert path.stat().st_size == expected_bytes == int(asset["bytes"]), asset["output"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == asset["output_sha256"], asset["output"]
    expected = curriculum_emoji()
    assert expected, "the curriculum should emit pictures"
    missing = sorted(emoji for emoji in expected if by_emoji.get(emoji) != {64, 120})
    assert missing == [], f"no firmware picture for {missing}"
    # The generated firmware table carries each picture as escaped UTF-8 and every example word.
    generated = (FIRMWARE / "generated" / "picture_assets.c").read_text(encoding="utf-8")
    cmake = (FIRMWARE / "CMakeLists.txt").read_text(encoding="utf-8")
    for emoji in expected:
        escaped = "".join(f"\\x{byte:02x}" for byte in emoji.encode("utf-8"))
        assert escaped in generated, emoji
    for asset in assets:
        assert f'"assets/pictures/{asset["name"]}-{asset["size"]}.bin"' in cmake, asset["name"]
    words = {str(asset["name"]) for asset in assets}
    from reachy_learning.curriculum.phonics.questions import _LETTERS

    assert {item.example for item in _LETTERS} <= words
    assert "rlb_picture_asset" in generated and "rlb_picture_for_word" in generated
    assert "LV_IMG_CF_TRUE_COLOR_ALPHA" in generated and "LV_IMG_CF_INDEXED_8BIT" in generated
    # Only the never-transformed 120 px pictures are palette images: LVGL draws
    # indexed images line by line and cannot zoom them, and the counting grid
    # zooms the 64 px pictures.
    assert generated.count("LV_IMG_CF_INDEXED_8BIT") == len({asset["name"] for asset in assets})
    assert "lv_img_set_zoom" in (FIRMWARE / "rlb_ui.c").read_text(encoding="utf-8")


def test_firmware_lays_out_every_visual_kind_with_pictures_and_keeps_the_controls() -> None:
    source = (FIRMWARE / "rlb_ui.c").read_text(encoding="utf-8")
    from reachy_learning.display.protocol import DeviceActivity

    kinds = [kind for kind in DeviceActivity.model_fields["visual_kind"].annotation.__args__[0].__args__ if kind != "asl_hand"]
    layout = source[source.index("static bool render_activity_layout"):source.index("static void render_visual")]
    for kind in kinds:
        assert f'strcmp(kind, "{kind}") == 0' in layout, kind
    assert "render_picture_choice" in source and "render_place_picture" in source and "rlb_geo_picture(" in source
    assert "rlb_picture_asset(emoji, false)" in source  # object grids use the 64 px pictures
    assert "rlb_picture_asset(emoji, true)" in source  # picture/word layouts use the 120 px pictures
    assert "rlb_picture_for_word(example_word, true)" in source
    assert "lv_font_montserrat_48" in source
    # The picture-less fallback (ASCII clue) and the count dots remain for safety.
    assert "rlb_activity_ascii_visual" in source and "add_object_dot" in source
    # Controls are unchanged.
    assert "#define RLB_BUTTON_WIDTH 214" in source and "#define RLB_BUTTON_HEIGHT 54" in source
    defaults = (ROOT / "firmware" / "esp32" / "sdkconfig.defaults").read_text(encoding="utf-8")
    assert "CONFIG_LV_FONT_MONTSERRAT_48=y" in defaults
