from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .database import ProgressDatabase


SESSION_FILTERS = ("all", "math", "phonics", "geography", "asl", "mixed")
RANGE_LIMITS = {"recent": 25, "all": 500}

COMPLETION_LABELS = {
    "in_progress": "Unfinished",
    "completed": "Completed normally",
    "completed_normally": "Completed normally",
    "stopped_early": "Stopped early",
    "legacy_unknown_finish": "Legacy session — finish unknown",
}


@dataclass(frozen=True, slots=True)
class DashboardQuery:
    learner_id: int
    lesson_type: str = "all"
    history_range: str = "recent"

    def __post_init__(self) -> None:
        if self.lesson_type not in SESSION_FILTERS:
            raise ValueError("Unknown lesson type filter")
        if self.history_range not in RANGE_LIMITS:
            raise ValueError("History range must be recent or all")


def _attempt_row(row: Any) -> dict[str, Any]:
    correct = bool(row["correct"])
    return {
        "attempt_id": int(row["attempt_id"]),
        "session_id": int(row["session_id"]),
        "domain": str(row["domain"]),
        "skill": str(row["skill"]),
        "question_id": str(row["question_id"]),
        "prompt": str(row["prompt"]),
        "expected_answer": str(row["expected_answer"]),
        "submitted_answer": str(row["submitted_answer"]),
        "result": "correct" if correct else "incorrect",
        "correct": correct,
        "skip_context": None,
        "created_at": str(row["created_at"]),
        **_voice_fields(row),
    }


def _voice_fields(row: Any) -> dict[str, Any]:
    """How the answer was confirmed and what the recognizer heard (never a vendor name)."""
    keys = row.keys()
    confidence = row["confidence"] if "confidence" in keys else None
    return {
        "confirmation": str(row["confirmation"]) if "confirmation" in keys and row["confirmation"] is not None else "typed",
        "transcript": str(row["transcript"]) if "transcript" in keys and row["transcript"] is not None else None,
        "candidate": str(row["candidate"]) if "candidate" in keys and row["candidate"] is not None else None,
        "confidence": round(float(confidence), 3) if confidence is not None else None,
        "interpreter_source": str(row["interpreter_source"]) if "interpreter_source" in keys and row["interpreter_source"] is not None else None,
    }


def _practice_row(row: Any) -> dict[str, Any]:
    return {
        "completion_id": int(row["completion_id"]),
        "session_id": int(row["session_id"]),
        "activity_id": str(row["activity_id"]),
        "letter": str(row["letter"]),
        "confirmation_method": str(row["confirmation_method"]),
        "outcome": str(row["outcome"]),
        "practiced_at": str(row["practiced_at"]),
    }


def _session_row(row: Any) -> dict[str, Any]:
    mixed_summary = (
        json.loads(str(row["summary_json"]))
        if row["summary_json"] is not None
        else None
    )
    completion = str(row["completion_status"])
    mixed_progress = (
        json.loads(str(row["progress_json"]))
        if "progress_json" in row.keys() and row["progress_json"] is not None
        else None
    )
    mixed_plan = (
        json.loads(str(row["plan_json"]))
        if "plan_json" in row.keys() and row["plan_json"] is not None
        else None
    )
    if (
        "mixed_completion_status" in row.keys()
        and row["mixed_completion_status"] is not None
    ):
        completion = str(row["mixed_completion_status"])
        if completion == "completed":
            completion = "completed_normally"
    if mixed_summary is not None:
        completion = str(mixed_summary.get("completion_status", completion))
    if completion == "completed":
        completion = "completed_normally"
    keys = row.keys()
    seed = row["seed"] if "seed" in keys else None
    return {
        "session_id": int(row["session_id"]),
        "lesson_type": str(row["lesson_type"]),
        # The curriculum seed replays the exact question order for this
        # session. Sessions recorded before per-session seeds have none.
        "seed": int(seed) if seed is not None else None,
        "started_at": str(row["started_at"]),
        "ended_at": str(row["ended_at"]) if row["ended_at"] is not None else None,
        "completion_status": completion,
        "completion_label": COMPLETION_LABELS.get(completion, completion.replace("_", " ").title()),
        "unfinished": row["ended_at"] is None,
        "stopped_early": completion == "stopped_early",
        "scored": {
            "math": {
                "attempts": int(row["math_attempts"]),
                "correct_attempts": int(row["math_correct"]),
            },
            "phonics": {
                "attempts": int(row["phonics_attempts"]),
                "correct_attempts": int(row["phonics_correct"]),
            },
            "geography": {
                "attempts": int(row["geography_attempts"]),
                "correct_attempts": int(row["geography_correct"]),
            },
        },
        "self_reported_practice": {
            "asl": {
                "manual_practice_count": int(row["asl_practice"]),
                "skip_count": (
                    mixed_summary.get("self_reported_practice", {})
                    .get("asl", {})
                    .get("skip_count")
                    if mixed_summary is not None
                    else mixed_progress.get("domain_counts", {}).get("asl", {}).get("skips")
                    if mixed_progress is not None
                    else None
                ),
            }
        },
        "mixed": (
            {
                "segments": (
                    mixed_summary.get("segments")
                    if mixed_summary is not None
                    else {
                        "planned": mixed_progress.get("planned"),
                        "completed": mixed_progress.get("completed"),
                    }
                ),
                "review": (
                    mixed_summary.get("review")
                    if mixed_summary is not None
                    else {
                        "queue": mixed_progress.get("review_queue", []),
                        "position": mixed_progress.get("review_position", 0),
                    }
                ),
                "plan": mixed_summary.get("plan") if mixed_summary is not None else mixed_plan,
            }
            if mixed_summary is not None or mixed_progress is not None
            else None
        ),
    }


class ParentProgressRepository:
    def __init__(self, database: ProgressDatabase) -> None:
        self.database = database

    @staticmethod
    def _session_select() -> str:
        return """
            SELECT h.id AS session_id, h.lesson_type, h.started_at, h.ended_at,
                   h.completion_status, h.seed,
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
        """

    def dashboard(self, query: DashboardQuery) -> dict[str, Any]:
        profile = self.database.get_profile(query.learner_id)
        where = "h.learner_id = ?"
        parameters: list[Any] = [query.learner_id]
        if query.lesson_type != "all":
            where += " AND h.lesson_type = ?"
            parameters.append(query.lesson_type)
        parameters.append(RANGE_LIMITS[query.history_range])
        with self.database._connect() as connection:
            sessions = connection.execute(
                self._session_select()
                + f"""
                  WHERE {where}
                  GROUP BY h.id
                  ORDER BY h.started_at DESC, h.id DESC
                  LIMIT ?
                  """,
                parameters,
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
                (query.learner_id,),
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
                ORDER BY a.created_at DESC, a.id DESC
                LIMIT 500
                """,
                (query.learner_id,),
            ).fetchall()
            practice = connection.execute(
                """
                SELECT pc.id AS completion_id, pc.session_id, pc.activity_id,
                       pc.letter, pc.confirmation_method, pc.outcome,
                       pc.practiced_at
                FROM practice_completions pc
                JOIN session_history h ON h.id = pc.session_id
                WHERE h.learner_id = ? AND pc.learner_id = ?
                ORDER BY pc.practiced_at DESC, pc.id DESC
                LIMIT 500
                """,
                (query.learner_id, query.learner_id),
            ).fetchall()
        return {
            "learner": profile.public_dict(),
            "filters": {
                "lesson_type": query.lesson_type,
                "range": query.history_range,
                "limit": RANGE_LIMITS[query.history_range],
            },
            "mastery": [
                {
                    "domain": str(row["domain"]),
                    "skill": str(row["skill"]),
                    "display_name": str(row["display_name"]),
                    "attempts": int(row["attempts"]),
                    "correct_attempts": int(row["correct_attempts"]),
                    "mastery_score": float(row["mastery_score"]),
                    "last_practiced": (
                        str(row["last_practiced"])
                        if row["last_practiced"] is not None
                        else None
                    ),
                }
                for row in mastery
            ],
            "sessions": [_session_row(row) for row in sessions],
            "attempt_history": [_attempt_row(row) for row in attempts],
            "asl_practice_history": [_practice_row(row) for row in practice],
        }

    def session_detail(self, learner_id: int, session_id: int) -> dict[str, Any]:
        self.database.get_profile(learner_id)
        with self.database._connect() as connection:
            row = connection.execute(
                self._session_select()
                + """
                  WHERE h.learner_id = ? AND h.id = ?
                  GROUP BY h.id
                  """,
                (learner_id, session_id),
            ).fetchone()
            if row is None:
                raise ValueError("Session was not found for this learner")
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
                WHERE h.learner_id = ? AND h.id = ?
                ORDER BY a.created_at, a.id
                """,
                (learner_id, session_id),
            ).fetchall()
            practice = connection.execute(
                """
                SELECT pc.id AS completion_id, pc.session_id, pc.activity_id,
                       pc.letter, pc.confirmation_method, pc.outcome,
                       pc.practiced_at
                FROM practice_completions pc
                JOIN session_history h ON h.id = pc.session_id
                WHERE h.learner_id = ? AND pc.learner_id = ? AND h.id = ?
                ORDER BY pc.practiced_at, pc.id
                """,
                (learner_id, learner_id, session_id),
            ).fetchall()
        detail = _session_row(row)
        detail["attempts"] = [_attempt_row(item) for item in attempts]
        detail["asl_practice"] = [_practice_row(item) for item in practice]
        return detail
