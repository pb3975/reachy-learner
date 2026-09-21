#!/usr/bin/env python3
"""Build the reviewed recorded-move catalog and the face model bundle on the laptop.

Usage:
  python scripts/build_move_catalog.py [--root data/moves] [--models data/models] [--offline DIR]

Fetches the two official Pollen Robotics move datasets and the YuNet face
model at the pinned revisions below (or reads them from `--offline DIR`
containing earlier snapshots), keeps only the allowlisted moves, re-measures
every trajectory, decodes each move's Ogg/Opus sound with ffmpeg to raw
22.05 kHz mono PCM trimmed to 3 s with a fade-out and a bounded peak, writes
`<root>/index.json` plus the trajectory and sound files, copies the face model
next to the other models, and records sources, licences, revisions, and
SHA-256 hashes in `docs/robot-moves-provenance.json`. It also prints the
allowlist table for `docs/robot-moves.md`.

Nothing here runs on the Pi: ship `<root>` and the model with
`deploy/pi/sync_presence_assets.sh`.
"""
from __future__ import annotations

import argparse
from array import array
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reachy_learning.robot.moves import (  # noqa: E402
    MAX_MOVE_SOUND_PEAK,
    MAX_MOVE_SOUND_SECONDS,
    MoveMoment,
    measure_trajectory,
)

SAMPLE_RATE = 22_050
DATASETS = {
    "pollen-robotics/reachy-mini-emotions-library": {
        "revision": "873ae49f0b89114b7e535eff0c1f7560d21d9357",
        "license": "apache-2.0",
        "url": "https://huggingface.co/datasets/pollen-robotics/reachy-mini-emotions-library",
    },
    "pollen-robotics/reachy-mini-dances-library": {
        "revision": "3564295e72d41c1271f46bf5540a3fcad9d5f669",
        "license": "apache-2.0",
        "url": "https://huggingface.co/datasets/pollen-robotics/reachy-mini-dances-library",
    },
}
FACE_MODEL = {
    "repo": "pollen-robotics/face_detection_yunet_2026may",
    "file": "face_detection_yunet_2026may.onnx",
    "revision": "2b8e922362946a0db67e861bae0f77826980effd",
    "license": "mit",
    "sha256": "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    "url": "https://huggingface.co/pollen-robotics/face_detection_yunet_2026may",
}
EMOTIONS = "pollen-robotics/reachy-mini-emotions-library"
DANCES = "pollen-robotics/reachy-mini-dances-library"

# The reviewed allowlist: short, child-friendly, measured within the bounds in
# robot/moves.py. Reviewed on 2026-09-05 from the offline measurements.
ALLOWLIST: dict[str, str] = {
    # emotes with native sounds
    "success1": EMOTIONS, "success2": EMOTIONS, "yes1": EMOTIONS, "proud1": EMOTIONS, "proud2": EMOTIONS,
    "cheerful1": EMOTIONS, "enthusiastic1": EMOTIONS, "laughing2": EMOTIONS, "amazed1": EMOTIONS,
    "surprised1": EMOTIONS, "welcoming1": EMOTIONS, "grateful1": EMOTIONS, "dance1": EMOTIONS,
    "oops1": EMOTIONS, "oops2": EMOTIONS, "understanding1": EMOTIONS, "understanding2": EMOTIONS,
    "inquiring1": EMOTIONS, "inquiring2": EMOTIONS, "attentive1": EMOTIONS, "thoughtful2": EMOTIONS,
    "calming1": EMOTIONS, "serenity1": EMOTIONS,
    # celebration and disappointment (owner request 2026-09-06)
    "laughing1": EMOTIONS, "downcast1": EMOTIONS, "resigned1": EMOTIONS, "displeased2": EMOTIONS,
    "no_sad1": EMOTIONS, "yes_sad1": EMOTIONS,
    # dances (motion only)
    "side_to_side_sway": DANCES, "groovy_sway_and_roll": DANCES, "head_tilt_roll": DANCES,
    "uh_huh_tilt": DANCES, "yeah_nod": DANCES, "simple_nod": DANCES, "dizzy_spin": DANCES,
    "interwoven_spirals": DANCES, "chicken_peck": DANCES,
}
MOMENTS: dict[MoveMoment, list[str]] = {
    MoveMoment.QUESTION: ["inquiring1", "attentive1", "inquiring2"],
    # Right answer: the biggest, happiest emotes, each with its own sound.
    MoveMoment.CORRECT: ["cheerful1", "enthusiastic1", "success1", "success2", "dance1", "laughing1", "amazed1", "yes1", "proud2"],
    # Wrong answer: clearly disappointed but gentle (oh no, downcast, resigned), each with its sound.
    MoveMoment.INCORRECT: ["downcast1", "no_sad1", "oops1", "resigned1", "yes_sad1", "oops2", "displeased2"],
    MoveMoment.HINT: ["thoughtful2", "understanding1", "inquiring2"],
    MoveMoment.BREAK: ["dance1", "side_to_side_sway", "groovy_sway_and_roll", "head_tilt_roll", "serenity1"],
    MoveMoment.CELEBRATE: ["cheerful1", "enthusiastic1", "proud2", "dance1", "dizzy_spin", "interwoven_spirals", "surprised1"],
    MoveMoment.SUMMARY: ["welcoming1", "grateful1", "proud1", "yeah_nod"],
    # Voice-turn lines: short nods and attentive tilts, motion only (no sound).
    MoveMoment.PROMPT: ["attentive1", "inquiring2", "yeah_nod", "simple_nod", "uh_huh_tilt", "chicken_peck"],
    MoveMoment.IDLE: [],
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(offline: Path | None, models: Path) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    if offline is not None:
        for name in DATASETS:
            paths[name] = offline / "datasets" / name.split("/")[1]
        paths["face"] = offline / "models" / FACE_MODEL["file"]
        return paths
    from huggingface_hub import hf_hub_download, snapshot_download

    cache = ROOT / "data" / "hf-snapshots"
    for name, facts in DATASETS.items():
        paths[name] = Path(
            snapshot_download(name, repo_type="dataset", revision=facts["revision"], local_dir=cache / name.split("/")[1])
        )
    paths["face"] = Path(
        hf_hub_download(FACE_MODEL["repo"], FACE_MODEL["file"], revision=FACE_MODEL["revision"], local_dir=cache / "face")
    )
    return paths


def decode_sound(source: Path, *, seconds: float = MAX_MOVE_SOUND_SECONDS, fade_seconds: float = 0.15) -> bytes:
    """Ogg/Opus → mono s16le PCM at SAMPLE_RATE, trimmed with a fade-out, peak-bounded."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit("ffmpeg is required to decode move sounds")
    fade_start = max(0.0, seconds - fade_seconds)
    result = subprocess.run(
        [
            ffmpeg, "-v", "error", "-i", str(source), "-t", f"{seconds:.3f}",
            "-af", f"afade=t=out:st={fade_start:.3f}:d={fade_seconds:.3f}",
            "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-acodec", "pcm_s16le", "-",
        ],
        capture_output=True,
        check=True,
    )
    pcm = result.stdout
    if len(pcm) % 2:
        pcm = pcm[:-1]
    samples = array("h", pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    peak = max((abs(sample) for sample in samples), default=0)
    if peak > MAX_MOVE_SOUND_PEAK:
        scale = MAX_MOVE_SOUND_PEAK / peak
        samples = array("h", (int(sample * scale) for sample in samples))
        if sys.byteorder == "big":
            samples.byteswap()
    return samples.tobytes()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(ROOT / "data" / "moves"))
    parser.add_argument("--models", default=str(ROOT / "data" / "models"))
    parser.add_argument("--offline", help="directory with datasets/<name>/ and models/<file> already fetched")
    parser.add_argument("--provenance", default=str(ROOT / "docs" / "robot-moves-provenance.json"))
    args = parser.parse_args()
    root, models = Path(args.root), Path(args.models)
    root.mkdir(parents=True, exist_ok=True)
    models.mkdir(parents=True, exist_ok=True)
    paths = fetch(Path(args.offline) if args.offline else None, models)

    face_source = paths["face"]
    face_digest = sha256(face_source)
    if face_digest != FACE_MODEL["sha256"]:
        raise SystemExit(f"face model hash mismatch: {face_digest}")
    face_target = models / FACE_MODEL["file"]
    shutil.copyfile(face_source, face_target)

    moves: dict[str, dict] = {}
    rows: list[str] = []
    for name, dataset in sorted(ALLOWLIST.items(), key=lambda item: (item[1], item[0])):
        source = paths[dataset] / f"{name}.json"
        move = json.loads(source.read_text(encoding="utf-8"))
        measurement, duration = measure_trajectory(move)
        if not measurement.within_bounds():
            raise SystemExit(f"{name} exceeds the allowlist bounds: {measurement}")
        target = root / f"{name}.json"
        shutil.copyfile(source, target)
        entry = {
            "dataset": dataset,
            "file": target.name,
            "sha256": sha256(target),
            "source_sha256": sha256(source),
            "duration_seconds": round(duration, 3),
            "measurement": measurement.public_dict(),
            "description": str(move.get("description", ""))[:160],
            "sound": None,
            "sound_seconds": 0.0,
            "sound_source_sha256": None,
        }
        sound_source = source.with_suffix(".ogg")
        if sound_source.exists():
            pcm = decode_sound(sound_source)
            sound_target = root / f"{name}.pcm"
            sound_target.write_bytes(pcm)
            entry["sound"] = sound_target.name
            entry["sound_seconds"] = round(len(pcm) / 2 / SAMPLE_RATE, 3)
            entry["sound_source_sha256"] = sha256(sound_source)
        moves[name] = entry
        m = measurement.public_dict()
        rows.append(
            f"| `{name}` | {dataset.split('/')[1].replace('reachy-mini-', '').replace('-library', '')} | {duration:.2f} | "
            f"{m['head_z_mm']} | {m['roll_degrees']} | {m['pitch_degrees']} | {m['yaw_degrees']} | {m['body_yaw_degrees']} | "
            f"{m['antenna_rad']} | {entry['sound_seconds'] if entry['sound'] else '—'} | "
            f"{', '.join(moment.value for moment, names in MOMENTS.items() if name in names) or '—'} |"
        )
    for moment, names in MOMENTS.items():
        for name in names:
            if name not in moves:
                raise SystemExit(f"moment {moment.value} lists {name}, which is not allowlisted")
    index = {
        "version": 1,
        "sample_rate": SAMPLE_RATE,
        "datasets": {name: {"revision": facts["revision"], "license": facts["license"]} for name, facts in DATASETS.items()},
        "moves": {name: {key: value for key, value in entry.items() if not key.startswith("source") and key != "sound_source_sha256"} for name, entry in moves.items()},
        "moments": {moment.value: names for moment, names in MOMENTS.items()},
    }
    (root / "index.json").write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")
    provenance = {
        "generated_by": "scripts/build_move_catalog.py",
        "datasets": {name: {**facts} for name, facts in DATASETS.items()},
        "face_model": {**FACE_MODEL, "bytes": face_target.stat().st_size},
        "moves": {
            name: {
                "dataset": entry["dataset"],
                "trajectory_sha256": entry["sha256"],
                "sound_source_sha256": entry["sound_source_sha256"],
                "sound_pcm_sha256": sha256(root / entry["sound"]) if entry["sound"] else None,
                "duration_seconds": entry["duration_seconds"],
                "sound_seconds": entry["sound_seconds"],
                "measurement": entry["measurement"],
            }
            for name, entry in moves.items()
        },
        "moments": index["moments"],
        "bounds": {
            "head_z_mm": 25.0, "roll_degrees": 30.0, "pitch_degrees": 30.0, "yaw_degrees": 45.0,
            "body_yaw_degrees": 30.0, "antenna_rad": 3.2, "seconds": 8.0, "sound_seconds": MAX_MOVE_SOUND_SECONDS,
            "sound_peak": MAX_MOVE_SOUND_PEAK,
        },
    }
    Path(args.provenance).write_text(json.dumps(provenance, indent=1, sort_keys=True), encoding="utf-8")
    print(f"wrote {len(moves)} moves to {root} and the face model to {face_target}")
    print("| Move | Set | Length s | Lift mm | Roll ° | Pitch ° | Yaw ° | Body yaw ° | Antennas rad | Sound s | Moments |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
