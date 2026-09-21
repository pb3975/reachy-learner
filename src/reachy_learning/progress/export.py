from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Iterable
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .database import ProgressDatabase
from .models import CurriculumConfiguration
from .parent import _session_row, _voice_fields


# 1.2 adds the geography domain: scored geography columns in sessions.csv and
# the geography settings in curriculum.json.
EXPORT_SCHEMA_VERSION = "1.2"
EXPORT_FILES = (
    "manifest.json",
    "curriculum.json",
    "sessions.csv",
    "attempts.csv",
    "asl_practice.csv",
    "skill_progress.csv",
)


def _application_version() -> str:
    try:
        return version("reachy-learning-buddy")
    except PackageNotFoundError:
        return "0.1.0"


def _safe_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _csv_bytes(columns: tuple[str, ...], rows: Iterable[dict[str, Any]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _safe_cell(row.get(column)) for column in columns})
    return output.getvalue().encode("utf-8")


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _curriculum_from_row(row: Any) -> CurriculumConfiguration:
    if row is None:
        return CurriculumConfiguration()
    return CurriculumConfiguration(
        enabled_lessons=tuple(json.loads(str(row["enabled_lessons_json"]))),
        default_lesson=str(row["default_lesson"]),
        math_items=int(row["math_items"]),
        phonics_items=int(row["phonics_items"]),
        asl_items=int(row["asl_items"]),
        review_items=int(row["review_items"]),
        breaks_after=tuple(json.loads(str(row["breaks_after_json"]))),
        geography_items=int(row["geography_items"]),
        geography_naming=bool(row["geography_naming"]),
        updated_at=str(row["updated_at"]),
    )


def build_learner_export(database: ProgressDatabase, learner_id: int) -> bytes:
    exported_at = datetime.now(timezone.utc).isoformat()
    with database._connect() as connection:
        connection.execute("BEGIN")
        profile = connection.execute(
            """
            SELECT id, slug, display_name, created_at, updated_at,
                   is_active, archived_at
            FROM learners WHERE id = ?
            """,
            (learner_id,),
        ).fetchone()
        if profile is None:
            raise ValueError("Learner profile was not found")
        curriculum = _curriculum_from_row(
            connection.execute(
                "SELECT * FROM curriculum_config WHERE learner_id = ?", (learner_id,)
            ).fetchone()
        )
        session_rows = connection.execute(
            """
            SELECT h.id AS session_id, h.lesson_type, h.started_at, h.ended_at,
                   h.completion_status,
                   COALESCE(SUM(CASE WHEN sk.domain = 'math' THEN 1 ELSE 0 END), 0)
                       AS math_attempts,
                   COALESCE(SUM(CASE WHEN sk.domain = 'math' AND a.correct = 1 THEN 1 ELSE 0 END), 0)
                       AS math_correct,
                   COALESCE(SUM(CASE WHEN sk.domain = 'phonics' THEN 1 ELSE 0 END), 0)
                       AS phonics_attempts,
                   COALESCE(SUM(CASE WHEN sk.domain = 'phonics' AND a.correct = 1 THEN 1 ELSE 0 END), 0)
                       AS phonics_correct,
                   COALESCE(SUM(CASE WHEN sk.domain = 'geography' THEN 1 ELSE 0 END), 0)
                       AS geography_attempts,
                   COALESCE(SUM(CASE WHEN sk.domain = 'geography' AND a.correct = 1 THEN 1 ELSE 0 END), 0)
                       AS geography_correct,
                   (SELECT COUNT(*) FROM practice_completions pc
                    WHERE pc.session_id = h.id) AS asl_practice,
                   m.summary_json, m.plan_json, m.progress_json,
                   m.completion_status AS mixed_completion_status
            FROM session_history h
            LEFT JOIN attempts a ON a.session_id = h.id
            LEFT JOIN skills sk ON sk.id = a.skill_id
            LEFT JOIN mixed_session_data m ON m.session_id = h.id
            WHERE h.learner_id = ?
            GROUP BY h.id
            ORDER BY h.started_at, h.id
            """,
            (learner_id,),
        ).fetchall()
        attempts = connection.execute(
            """
            SELECT a.id AS attempt_id, a.session_id, sk.domain,
                   sk.slug AS skill, a.question_id, a.prompt,
                   a.expected_answer, a.submitted_answer, a.correct,
                   a.created_at, a.transcript, a.candidate, a.confidence,
                   a.interpreter_source, a.confirmation
            FROM attempts a
            JOIN skills sk ON sk.id = a.skill_id
            JOIN session_history h ON h.id = a.session_id
            WHERE h.learner_id = ?
            ORDER BY a.created_at, a.id
            """,
            (learner_id,),
        ).fetchall()
        practices = connection.execute(
            """
            SELECT pc.id AS completion_id, pc.session_id, pc.activity_id,
                   pc.letter, pc.confirmation_method, pc.outcome,
                   pc.practiced_at
            FROM practice_completions pc
            JOIN session_history h ON h.id = pc.session_id
            WHERE pc.learner_id = ? AND h.learner_id = ?
            ORDER BY pc.practiced_at, pc.id
            """,
            (learner_id, learner_id),
        ).fetchall()
        mastery = connection.execute(
            """
            SELECT sk.domain, sk.slug AS skill, sk.display_name,
                   p.attempts, p.correct_attempts, p.mastery_score,
                   p.last_practiced
            FROM skill_progress p
            JOIN skills sk ON sk.id = p.skill_id
            WHERE p.learner_id = ?
            ORDER BY sk.domain, sk.slug
            """,
            (learner_id,),
        ).fetchall()

    sessions = []
    for row in session_rows:
        item = _session_row(row)
        sessions.append(
            {
                "session_id": item["session_id"],
                "lesson_type": item["lesson_type"],
                "started_at": item["started_at"],
                "ended_at": item["ended_at"],
                "completion_status": item["completion_status"],
                "completion_label": item["completion_label"],
                "math_attempts": item["scored"]["math"]["attempts"],
                "math_correct_attempts": item["scored"]["math"]["correct_attempts"],
                "phonics_attempts": item["scored"]["phonics"]["attempts"],
                "phonics_correct_attempts": item["scored"]["phonics"]["correct_attempts"],
                "geography_attempts": item["scored"]["geography"]["attempts"],
                "geography_correct_attempts": item["scored"]["geography"]["correct_attempts"],
                "asl_manual_practice_count": item["self_reported_practice"]["asl"]["manual_practice_count"],
                "asl_skip_count": item["self_reported_practice"]["asl"]["skip_count"],
                "mixed_segments_json": (
                    json.dumps(item["mixed"]["segments"], sort_keys=True)
                    if item["mixed"] is not None
                    else None
                ),
                "mixed_review_json": (
                    json.dumps(item["mixed"]["review"], sort_keys=True)
                    if item["mixed"] is not None
                    else None
                ),
            }
        )

    manifest = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "exported_at": exported_at,
        "application_version": _application_version(),
        "learner_profile": {
            "id": int(profile["id"]),
            "slug": str(profile["slug"]),
            "nickname": str(profile["display_name"]),
            "created_at": str(profile["created_at"]),
            "updated_at": str(profile["updated_at"]),
            "active": bool(profile["is_active"]),
            "archived": profile["archived_at"] is not None,
        },
        "files": {
            "curriculum.json": "Enabled lessons, default lesson, mixed-session lengths and breaks, and the geography settings.",
            "sessions.csv": "One row per standalone or mixed session, with scored domains (math, phonics, geography) separate from ASL practice.",
            "attempts.csv": (
                "Chronological scored math, phonics, and geography attempts only, with how each answer was "
                "confirmed (typed, tap, voice_echo, voice_yes) and what the recognizer heard."
            ),
            "asl_practice.csv": "Chronological manual, self-reported ASL practice only.",
            "skill_progress.csv": "Current math, phonics, and geography mastery by stable skill.",
        },
    }
    contents = {
        "manifest.json": _json_bytes(manifest),
        "curriculum.json": _json_bytes(curriculum.public_dict()),
        "sessions.csv": _csv_bytes(
            (
                "session_id", "lesson_type", "started_at", "ended_at",
                "completion_status", "completion_label", "math_attempts", "math_correct_attempts",
                "phonics_attempts", "phonics_correct_attempts",
                "geography_attempts", "geography_correct_attempts",
                "asl_manual_practice_count", "asl_skip_count",
                "mixed_segments_json", "mixed_review_json",
            ),
            sessions,
        ),
        "attempts.csv": _csv_bytes(
            (
                "attempt_id", "session_id", "domain", "skill", "question_id",
                "prompt", "expected_answer", "submitted_answer", "result",
                "correct", "created_at", "confirmation", "transcript",
                "candidate", "confidence", "interpreter_source",
            ),
            (
                {
                    "attempt_id": int(row["attempt_id"]),
                    "session_id": int(row["session_id"]),
                    "domain": str(row["domain"]),
                    "skill": str(row["skill"]),
                    "question_id": str(row["question_id"]),
                    "prompt": str(row["prompt"]),
                    "expected_answer": str(row["expected_answer"]),
                    "submitted_answer": str(row["submitted_answer"]),
                    "result": "correct" if bool(row["correct"]) else "incorrect",
                    "correct": bool(row["correct"]),
                    "created_at": str(row["created_at"]),
                    **_voice_fields(row),
                }
                for row in attempts
            ),
        ),
        "asl_practice.csv": _csv_bytes(
            (
                "completion_id", "session_id", "activity_id", "letter",
                "confirmation_method", "outcome", "practiced_at",
            ),
            (dict(row) for row in practices),
        ),
        "skill_progress.csv": _csv_bytes(
            (
                "domain", "skill", "display_name", "attempts",
                "correct_attempts", "mastery_score", "last_practiced",
            ),
            (dict(row) for row in mastery),
        ),
    }

    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for filename in EXPORT_FILES:
            info = ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, contents[filename])
    return output.getvalue()
