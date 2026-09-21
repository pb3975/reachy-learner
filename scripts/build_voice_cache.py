#!/usr/bin/env python3
"""Build or extend a sentence voice cache with ElevenLabs on the laptop.

Usage:
  python scripts/build_voice_cache.py --list-voices --env-file PATH
  python scripts/build_voice_cache.py --voice-id ID --voice NAME [--preview-only] [--dry-run]

The API key is read from ELEVEN_LABS_API_KEY in the environment or from the
named env file (that one variable only); it is never printed. Output goes to
data/voice-cache/<NAME>/ (ignored by Git) as raw 22.05 kHz mono PCM clips plus
index.json. Sentences already cached are skipped, so re-runs only pay for new
text. `--dry-run` prints the sentence count and character cost without calling
the API; `--preview-only` caches just the preview sentences for a voice.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reachy_learning.audio.cache import VoiceCache  # noqa: E402
from reachy_learning.audio.cues import CUE_NAMES, write_cue_directory  # noqa: E402
from reachy_learning.curriculum.utterances import enumerate_spoken_sentences, preview_sentences  # noqa: E402

API = "https://api.elevenlabs.io/v1"
SAMPLE_RATE = 22_050
DEFAULT_MODEL = "eleven_multilingual_v2"
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def read_key(env_file: str | None) -> str:
    key = os.environ.get("ELEVEN_LABS_API_KEY", "").strip()
    if not key and env_file:
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            if line.startswith("ELEVEN_LABS_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
                break
    if not key or any(char.isspace() for char in key):
        raise SystemExit("ELEVEN_LABS_API_KEY is required (environment or --env-file)")
    return key


def api(key: str, method: str, path: str, body: dict | None = None, *, accept: str = "application/json") -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        f"{API}{path}", data=data, method=method,
        headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": accept},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:200].replace(key, "[redacted]")
            if error.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise SystemExit(f"ElevenLabs request failed ({error.code}): {detail}") from None
    raise SystemExit("ElevenLabs request failed after retries")


def list_voices(key: str) -> None:
    voices = json.loads(api(key, "GET", "/voices"))["voices"]
    for voice in voices:
        labels = voice.get("labels") or {}
        print(f"{voice['voice_id']}  {voice['name']}  [{voice.get('category', '')}] "
              f"{labels.get('gender', '')}/{labels.get('age', '')}/{labels.get('accent', '')} {labels.get('use_case', '')}")


def synthesize(key: str, voice_id: str, text: str, *, model: str, speed: float, stability: float, similarity: float) -> bytes:
    body = {
        "text": text,
        "model_id": model,
        "output_format": f"pcm_{SAMPLE_RATE}",
        "voice_settings": {"stability": stability, "similarity_boost": similarity, "style": 0.0, "speed": speed, "use_speaker_boost": True},
    }
    pcm = api(key, "POST", f"/text-to-speech/{voice_id}?output_format=pcm_{SAMPLE_RATE}", body, accept="audio/pcm")
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return pcm


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", help="file containing ELEVEN_LABS_API_KEY=... (only that variable is read)")
    parser.add_argument("--list-voices", action="store_true")
    parser.add_argument("--voice-id", help="ElevenLabs voice_id")
    parser.add_argument("--voice", help="cache slug, for example jessica")
    parser.add_argument("--root", default=str(ROOT / "data" / "voice-cache"))
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--speed", type=float, default=0.9, help="0.7-1.2; slower suits a four-year-old")
    parser.add_argument("--stability", type=float, default=0.55)
    parser.add_argument("--similarity", type=float, default=0.8)
    parser.add_argument("--preview-only", action="store_true", help="cache only the preview sentences")
    parser.add_argument("--dry-run", action="store_true", help="count sentences and characters; no API calls")
    parser.add_argument("--cues", action="store_true", help="write the procedural sound cues under <root>/cues (no API calls)")
    args = parser.parse_args()

    if args.cues:
        directory = write_cue_directory(Path(args.root) / "cues")
        print(f"wrote {len(CUE_NAMES)} procedural cues to {directory}")
        return

    sentences = preview_sentences() if args.preview_only else enumerate_spoken_sentences()
    characters = sum(len(sentence) for sentence in sentences)
    if args.dry_run:
        print(f"sentences={len(sentences)} characters={characters} estimated_usd={characters / 1000 * 0.30:.2f} (multilingual v2 pay-as-you-go)")
        return
    key = read_key(args.env_file)
    if args.list_voices:
        list_voices(key)
        return
    if not args.voice_id or not args.voice or not _SLUG.fullmatch(args.voice):
        raise SystemExit("--voice-id and a slug --voice (lowercase letters, digits, - or _) are required")
    if not 0.7 <= args.speed <= 1.2:
        raise SystemExit("--speed must be between 0.7 and 1.2")
    directory = Path(args.root) / args.voice
    cache = VoiceCache.create(
        directory, voice=args.voice, sample_rate=SAMPLE_RATE, engine="elevenlabs", model=args.model,
        voice_settings={"voice_id": args.voice_id, "speed": args.speed, "stability": args.stability, "similarity_boost": args.similarity},
    )
    missing = cache.missing(sentences)
    print(f"voice={args.voice} cached={len(cache)} to_synthesize={len(missing)} characters={sum(len(s) for s in missing)}")
    for index, sentence in enumerate(missing, 1):
        pcm = synthesize(key, args.voice_id, sentence, model=args.model, speed=args.speed, stability=args.stability, similarity=args.similarity)
        if not pcm:
            print(f"  skipped (no audio): {sentence}")
            continue
        cache.put(sentence, pcm)
        print(f"  [{index}/{len(missing)}] {len(pcm) / (2 * SAMPLE_RATE):.2f}s  {sentence}")
        time.sleep(0.15)
    remaining = cache.missing(enumerate_spoken_sentences())
    print(f"done: clips={len(cache)} uncached_curriculum_sentences={len(remaining)}")


if __name__ == "__main__":
    main()
