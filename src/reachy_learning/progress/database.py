from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reachy_learning.seeds import new_seed_salt

from .mastery import update_mastery
from .models import (
    AttemptResult,
    CurriculumConfiguration,
    LearnerProfile,
    PracticeCompletion,
    SkillProgress,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_nickname(value: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", value).split())
    if not normalized:
        raise ValueError("Nickname cannot be blank")
    if len(normalized) > 40:
        raise ValueError("Nickname must be 40 characters or fewer")
    if any(unicodedata.category(character).startswith("C") for character in normalized):
        raise ValueError("Nickname contains unsafe control characters")
    return normalized


def _nickname_key(value: str) -> str:
    return normalize_nickname(value).casefold()


def _slug_base(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value.casefold()).strip("-")
    return slug[:60].rstrip("-") or "learner"


def _nickname_with_suffix(value: str, suffix: int) -> str:
    suffix_text = f" ({suffix})"
    return f"{value[: 40 - len(suffix_text)].rstrip()}{suffix_text}"


class ProgressDatabase:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS learners (
                    id INTEGER PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    normalized_name TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    archived_at TEXT,
                    seed_salt TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS skills (
                    id INTEGER PRIMARY KEY,
                    domain TEXT NOT NULL,
                    slug TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skill_progress (
                    learner_id INTEGER NOT NULL REFERENCES learners(id),
                    skill_id INTEGER NOT NULL REFERENCES skills(id),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct_attempts INTEGER NOT NULL DEFAULT 0,
                    mastery_score REAL NOT NULL DEFAULT 0,
                    last_practiced TEXT,
                    PRIMARY KEY (learner_id, skill_id)
                );

                CREATE TABLE IF NOT EXISTS session_history (
                    id INTEGER PRIMARY KEY,
                    learner_id INTEGER NOT NULL REFERENCES learners(id),
                    lesson_type TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct_attempts INTEGER NOT NULL DEFAULT 0,
                    completion_status TEXT NOT NULL DEFAULT 'in_progress',
                    seed INTEGER
                );

                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY,
                    session_id INTEGER NOT NULL REFERENCES session_history(id),
                    skill_id INTEGER NOT NULL REFERENCES skills(id),
                    question_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    expected_answer TEXT NOT NULL,
                    submitted_answer TEXT NOT NULL,
                    correct INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS practice_completions (
                    id INTEGER PRIMARY KEY,
                    learner_id INTEGER NOT NULL REFERENCES learners(id),
                    session_id INTEGER NOT NULL REFERENCES session_history(id),
                    activity_id TEXT NOT NULL,
                    letter TEXT NOT NULL,
                    confirmation_method TEXT NOT NULL
                        CHECK (confirmation_method = 'manual'),
                    outcome TEXT NOT NULL
                        CHECK (outcome = 'self_reported'),
                    practiced_at TEXT NOT NULL,
                    UNIQUE (session_id, activity_id)
                );

                CREATE TABLE IF NOT EXISTS mixed_session_data (
                    session_id INTEGER PRIMARY KEY
                        REFERENCES session_history(id),
                    plan_json TEXT NOT NULL,
                    progress_json TEXT NOT NULL,
                    summary_json TEXT,
                    completion_status TEXT NOT NULL
                        CHECK (completion_status IN
                            ('in_progress', 'completed', 'stopped_early')),
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS curriculum_config (
                    learner_id INTEGER PRIMARY KEY REFERENCES learners(id),
                    enabled_lessons_json TEXT NOT NULL,
                    default_lesson TEXT NOT NULL,
                    math_items INTEGER NOT NULL,
                    phonics_items INTEGER NOT NULL,
                    asl_items INTEGER NOT NULL,
                    review_items INTEGER NOT NULL,
                    breaks_after_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    geography_items INTEGER NOT NULL DEFAULT 0,
                    geography_naming INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            self._migrate_current_main(connection)

    @staticmethod
    def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
        return {
            str(row["name"])
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }

    def _migrate_current_main(self, connection: sqlite3.Connection) -> None:
        learner_columns = self._columns(connection, "learners")
        additions = {
            "updated_at": "TEXT",
            "normalized_name": "TEXT",
            "is_active": "INTEGER NOT NULL DEFAULT 0",
            "archived_at": "TEXT",
            "seed_salt": "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in additions.items():
            if name not in learner_columns:
                connection.execute(f"ALTER TABLE learners ADD COLUMN {name} {definition}")
        attempt_columns = self._columns(connection, "attempts")
        attempt_additions = {
            "transcript": "TEXT",
            "candidate": "TEXT",
            "confidence": "REAL",
            "interpreter_source": "TEXT",
            "confirmation": "TEXT NOT NULL DEFAULT 'typed'",
        }
        for name, definition in attempt_additions.items():
            if name not in attempt_columns:
                connection.execute(f"ALTER TABLE attempts ADD COLUMN {name} {definition}")
        # Older learners have no curriculum salt; give each one its own so
        # their sessions stop sharing a question order.
        for row in connection.execute(
            "SELECT id FROM learners WHERE seed_salt IS NULL OR seed_salt = ''"
        ).fetchall():
            connection.execute(
                "UPDATE learners SET seed_salt = ? WHERE id = ?",
                (new_seed_salt(), int(row["id"])),
            )
        # Geography arrived after the curriculum table: older rows keep the
        # segment off and spoken capital naming off, exactly as before.
        curriculum_columns = self._columns(connection, "curriculum_config")
        for name, definition in (
            ("geography_items", "INTEGER NOT NULL DEFAULT 0"),
            ("geography_naming", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in curriculum_columns:
                connection.execute(f"ALTER TABLE curriculum_config ADD COLUMN {name} {definition}")
        session_columns = self._columns(connection, "session_history")
        if "seed" not in session_columns:
            # Sessions recorded before per-session seeds keep a NULL seed: they
            # cannot be replayed, and the parent view says so.
            connection.execute("ALTER TABLE session_history ADD COLUMN seed INTEGER")
        if "completion_status" not in session_columns:
            connection.execute(
                "ALTER TABLE session_history ADD COLUMN completion_status TEXT NOT NULL DEFAULT 'in_progress'"
            )
            connection.execute(
                """
                UPDATE session_history AS h
                SET completion_status = CASE
                    WHEN h.lesson_type = 'mixed' AND EXISTS (
                        SELECT 1 FROM mixed_session_data m WHERE m.session_id = h.id
                    ) THEN (
                        SELECT CASE m.completion_status
                            WHEN 'completed' THEN 'completed_normally'
                            WHEN 'stopped_early' THEN 'stopped_early'
                            ELSE CASE WHEN h.ended_at IS NULL
                                THEN 'in_progress'
                                ELSE 'legacy_unknown_finish'
                            END
                        END
                        FROM mixed_session_data m WHERE m.session_id = h.id
                    )
                    WHEN h.ended_at IS NULL THEN 'in_progress'
                    ELSE 'legacy_unknown_finish'
                END
                """
            )

        now = _utc_now()
        rows = connection.execute(
            "SELECT id, display_name, created_at FROM learners ORDER BY id"
        ).fetchall()
        used_nickname_keys: set[str] = set()
        for row in rows:
            nickname = normalize_nickname(str(row["display_name"]))
            base_nickname = nickname
            suffix = 2
            while _nickname_key(nickname) in used_nickname_keys:
                nickname = _nickname_with_suffix(base_nickname, suffix)
                suffix += 1
            used_nickname_keys.add(_nickname_key(nickname))
            connection.execute(
                """
                UPDATE learners
                SET display_name = ?, updated_at = COALESCE(updated_at, created_at, ?),
                    normalized_name = ?
                WHERE id = ?
                """,
                (nickname, now, _nickname_key(nickname), int(row["id"])),
            )

        if not rows:
            connection.execute(
                """
                INSERT INTO learners
                    (slug, display_name, created_at, updated_at, normalized_name,
                     is_active, archived_at)
                VALUES ('demo-child', 'Demo Child', ?, ?, 'demo child', 1, NULL)
                """,
                (now, now),
            )
        active_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM learners WHERE is_active = 1 AND archived_at IS NULL"
            ).fetchone()[0]
        )
        if active_count != 1:
            connection.execute("UPDATE learners SET is_active = 0")
            replacement = connection.execute(
                """
                SELECT id FROM learners WHERE archived_at IS NULL
                ORDER BY CASE WHEN slug = 'demo-child' THEN 0 ELSE 1 END, id LIMIT 1
                """
            ).fetchone()
            if replacement is None:
                raise RuntimeError("A local installation must have an active learner")
            connection.execute(
                "UPDATE learners SET is_active = 1 WHERE id = ?",
                (int(replacement["id"]),),
            )
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_learner
            ON learners(is_active) WHERE is_active = 1
            """
        )

    @staticmethod
    def _profile_from_row(row: sqlite3.Row) -> LearnerProfile:
        return LearnerProfile(
            learner_id=int(row["id"]),
            slug=str(row["slug"]),
            nickname=str(row["display_name"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            active=bool(row["is_active"]),
            archived=row["archived_at"] is not None,
        )

    def list_profiles(self, *, include_archived: bool = True) -> list[LearnerProfile]:
        where = "" if include_archived else "WHERE archived_at IS NULL"
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT id, slug, display_name, created_at, updated_at,
                       is_active, archived_at
                FROM learners {where}
                ORDER BY archived_at IS NOT NULL, display_name COLLATE NOCASE, id
                """
            ).fetchall()
        return [self._profile_from_row(row) for row in rows]

    def get_profile(self, learner_id: int) -> LearnerProfile:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, slug, display_name, created_at, updated_at,
                       is_active, archived_at
                FROM learners WHERE id = ?
                """,
                (learner_id,),
            ).fetchone()
        if row is None:
            raise ValueError("Learner profile was not found")
        return self._profile_from_row(row)

    def get_profile_by_slug(self, slug: str) -> LearnerProfile | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, slug, display_name, created_at, updated_at,
                       is_active, archived_at
                FROM learners WHERE slug = ?
                """,
                (slug,),
            ).fetchone()
        return self._profile_from_row(row) if row is not None else None

    def get_active_profile(self) -> LearnerProfile:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, slug, display_name, created_at, updated_at,
                       is_active, archived_at
                FROM learners
                WHERE is_active = 1 AND archived_at IS NULL
                """
            ).fetchone()
        if row is None:
            raise RuntimeError("No active learner profile is configured")
        return self._profile_from_row(row)

    @staticmethod
    def _nickname_available(
        connection: sqlite3.Connection, nickname: str, *, excluding_id: int | None = None
    ) -> None:
        key = _nickname_key(nickname)
        row = connection.execute(
            """
            SELECT id FROM learners
            WHERE normalized_name = ? AND (? IS NULL OR id != ?)
            """,
            (key, excluding_id, excluding_id),
        ).fetchone()
        if row is not None:
            raise ValueError("A learner with that nickname already exists")

    @staticmethod
    def _collision_safe_nickname(
        connection: sqlite3.Connection, nickname: str
    ) -> str:
        nickname = normalize_nickname(nickname)
        base_nickname = nickname
        suffix = 2
        while connection.execute(
            "SELECT 1 FROM learners WHERE normalized_name = ?",
            (_nickname_key(nickname),),
        ).fetchone() is not None:
            nickname = _nickname_with_suffix(base_nickname, suffix)
            suffix += 1
        return nickname

    def create_profile(self, nickname: str) -> LearnerProfile:
        nickname = normalize_nickname(nickname)
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._nickname_available(connection, nickname)
            base = _slug_base(nickname)
            slug = base
            suffix = 2
            while connection.execute(
                "SELECT 1 FROM learners WHERE slug = ?", (slug,)
            ).fetchone() is not None:
                suffix_text = f"-{suffix}"
                slug = f"{base[: 60 - len(suffix_text)].rstrip('-')}{suffix_text}"
                suffix += 1
            cursor = connection.execute(
                """
                INSERT INTO learners
                    (slug, display_name, created_at, updated_at, normalized_name,
                     is_active, archived_at, seed_salt)
                VALUES (?, ?, ?, ?, ?, 0, NULL, ?)
                """,
                (slug, nickname, now, now, _nickname_key(nickname), new_seed_salt()),
            )
            learner_id = int(cursor.lastrowid)
        return self.get_profile(learner_id)

    def rename_profile(self, learner_id: int, nickname: str) -> LearnerProfile:
        nickname = normalize_nickname(nickname)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT archived_at FROM learners WHERE id = ?", (learner_id,)
            ).fetchone()
            if existing is None:
                raise ValueError("Learner profile was not found")
            if existing["archived_at"] is not None:
                raise ValueError("Archived learner profiles cannot be renamed")
            self._nickname_available(connection, nickname, excluding_id=learner_id)
            connection.execute(
                """
                UPDATE learners
                SET display_name = ?, normalized_name = ?, updated_at = ?
                WHERE id = ?
                """,
                (nickname, _nickname_key(nickname), _utc_now(), learner_id),
            )
        return self.get_profile(learner_id)

    def activate_profile(self, learner_id: int) -> LearnerProfile:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute(
                "SELECT archived_at FROM learners WHERE id = ?", (learner_id,)
            ).fetchone()
            if target is None:
                raise ValueError("Learner profile was not found")
            if target["archived_at"] is not None:
                raise ValueError("An archived learner cannot be made active")
            now = _utc_now()
            connection.execute(
                "UPDATE learners SET is_active = 0, updated_at = ? WHERE is_active = 1",
                (now,),
            )
            connection.execute(
                "UPDATE learners SET is_active = 1, updated_at = ? WHERE id = ?",
                (now, learner_id),
            )
        return self.get_profile(learner_id)

    def archive_profile(
        self, learner_id: int, *, replacement_id: int | None = None
    ) -> LearnerProfile:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute(
                "SELECT is_active, archived_at FROM learners WHERE id = ?", (learner_id,)
            ).fetchone()
            if target is None:
                raise ValueError("Learner profile was not found")
            if target["archived_at"] is not None:
                raise ValueError("Learner profile is already archived")
            active = bool(target["is_active"])
            if active and replacement_id is None:
                raise ValueError("Choose a replacement before archiving the active learner")
            if replacement_id == learner_id:
                raise ValueError("The replacement learner must be different")
            now = _utc_now()
            if active:
                replacement = connection.execute(
                    "SELECT archived_at FROM learners WHERE id = ?", (replacement_id,)
                ).fetchone()
                if replacement is None or replacement["archived_at"] is not None:
                    raise ValueError("Replacement learner must be an available profile")
                connection.execute(
                    "UPDATE learners SET is_active = 0, updated_at = ? WHERE id = ?",
                    (now, learner_id),
                )
                connection.execute(
                    "UPDATE learners SET is_active = 1, updated_at = ? WHERE id = ?",
                    (now, replacement_id),
                )
            connection.execute(
                """
                UPDATE learners SET is_active = 0, archived_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, learner_id),
            )
        return self.get_profile(learner_id)

    def ensure_learner(self, slug: str, display_name: str | None = None) -> int:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT id, archived_at FROM learners WHERE slug = ?", (slug,)
            ).fetchone()
            if row is not None:
                if row["archived_at"] is not None:
                    raise ValueError("Archived learner profiles cannot start sessions")
                return int(row["id"])

            nickname = self._collision_safe_nickname(
                connection, display_name or slug.replace("-", " ").title()
            )
            now = _utc_now()
            cursor = connection.execute(
                """
                INSERT INTO learners
                    (slug, display_name, created_at, updated_at, normalized_name,
                     is_active, archived_at, seed_salt)
                VALUES (?, ?, ?, ?, ?, 0, NULL, ?)
                """,
                (slug, nickname, now, now, _nickname_key(nickname), new_seed_salt()),
            )
            return int(cursor.lastrowid)

    def get_seed_salt(self, learner_id: int) -> str:
        """The learner's curriculum salt, creating one if an old row lacks it."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT seed_salt FROM learners WHERE id = ?", (learner_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Learner profile was not found")
            salt = str(row["seed_salt"] or "")
            if not salt:
                salt = new_seed_salt()
                connection.execute(
                    "UPDATE learners SET seed_salt = ? WHERE id = ?", (salt, learner_id)
                )
            return salt

    def start_session(self, learner_id: int, lesson_type: str) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO session_history (learner_id, lesson_type, started_at) VALUES (?, ?, ?)",
                (learner_id, lesson_type, _utc_now()),
            )
            return int(cursor.lastrowid)

    def record_session_seed(self, session_id: int, seed: int) -> None:
        """Store the curriculum seed a session actually used, so it can be replayed."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE session_history SET seed = ? WHERE id = ?", (int(seed), session_id)
            )

    def finish_session(
        self,
        session_id: int,
        attempts: int,
        correct: int,
        *,
        completed_normally: bool,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE session_history
                SET ended_at = ?, attempts = ?, correct_attempts = ?,
                    completion_status = ?
                WHERE id = ?
                """,
                (
                    _utc_now(),
                    attempts,
                    correct,
                    "completed" if completed_normally else "stopped_early",
                    session_id,
                ),
            )

    def get_curriculum(
        self, learner_id: int, *, allow_archived: bool = False
    ) -> CurriculumConfiguration:
        profile = self.get_profile(learner_id)
        if profile.archived and not allow_archived:
            raise ValueError("Archived learner profiles cannot be configured")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM curriculum_config WHERE learner_id = ?", (learner_id,)
            ).fetchone()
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

    def save_curriculum(
        self, learner_id: int, configuration: CurriculumConfiguration
    ) -> CurriculumConfiguration:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            profile = connection.execute(
                "SELECT archived_at FROM learners WHERE id = ?", (learner_id,)
            ).fetchone()
            if profile is None:
                raise ValueError("Learner profile was not found")
            if profile["archived_at"] is not None:
                raise ValueError("Archived learner profiles cannot be configured")
            updated_at = _utc_now()
            connection.execute(
                """
                INSERT INTO curriculum_config
                    (learner_id, enabled_lessons_json, default_lesson,
                     math_items, phonics_items, asl_items, review_items,
                     breaks_after_json, updated_at, geography_items, geography_naming)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learner_id) DO UPDATE SET
                    enabled_lessons_json = excluded.enabled_lessons_json,
                    default_lesson = excluded.default_lesson,
                    math_items = excluded.math_items,
                    phonics_items = excluded.phonics_items,
                    asl_items = excluded.asl_items,
                    review_items = excluded.review_items,
                    breaks_after_json = excluded.breaks_after_json,
                    updated_at = excluded.updated_at,
                    geography_items = excluded.geography_items,
                    geography_naming = excluded.geography_naming
                """,
                (
                    learner_id,
                    json.dumps(list(configuration.enabled_lessons)),
                    configuration.default_lesson,
                    configuration.math_items,
                    configuration.phonics_items,
                    configuration.asl_items,
                    configuration.review_items,
                    json.dumps(list(configuration.breaks_after)),
                    updated_at,
                    configuration.geography_items,
                    int(configuration.geography_naming),
                ),
            )
        return self.get_curriculum(learner_id)

    def start_mixed_session(
        self,
        session_id: int,
        *,
        plan: dict[str, object],
        progress: dict[str, object],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO mixed_session_data
                    (session_id, plan_json, progress_json, completion_status,
                     updated_at)
                VALUES (?, ?, ?, 'in_progress', ?)
                """,
                (
                    session_id,
                    json.dumps(plan, sort_keys=True),
                    json.dumps(progress, sort_keys=True),
                    _utc_now(),
                ),
            )

    def update_mixed_session(
        self, session_id: int, progress: dict[str, object]
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE mixed_session_data
                SET progress_json = ?, updated_at = ?
                WHERE session_id = ? AND completion_status = 'in_progress'
                """,
                (json.dumps(progress, sort_keys=True), _utc_now(), session_id),
            )

    def finish_mixed_session(
        self,
        session_id: int,
        *,
        progress: dict[str, object],
        summary: dict[str, object],
        completed_normally: bool,
    ) -> None:
        status = "completed" if completed_normally else "stopped_early"
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE mixed_session_data
                SET progress_json = ?, summary_json = ?, completion_status = ?,
                    updated_at = ?
                WHERE session_id = ? AND completion_status = 'in_progress'
                """,
                (
                    json.dumps(progress, sort_keys=True),
                    json.dumps(summary, sort_keys=True),
                    status,
                    _utc_now(),
                    session_id,
                ),
            )

    def get_mixed_session(self, session_id: int) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT session_id, plan_json, progress_json, summary_json,
                       completion_status, updated_at
                FROM mixed_session_data WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
        return self._mixed_session_row(row) if row is not None else None

    def get_mixed_session_summaries(
        self, learner_slug: str
    ) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT m.session_id, m.plan_json, m.progress_json,
                       m.summary_json, m.completion_status, m.updated_at,
                       h.started_at, h.ended_at
                FROM mixed_session_data m
                JOIN session_history h ON h.id = m.session_id
                JOIN learners l ON l.id = h.learner_id
                WHERE l.slug = ? AND m.summary_json IS NOT NULL
                ORDER BY m.session_id DESC
                """,
                (learner_slug,),
            ).fetchall()
        return [self._mixed_session_row(row) for row in rows]

    @staticmethod
    def _mixed_session_row(row: sqlite3.Row) -> dict[str, object]:
        result: dict[str, object] = {
            "session_id": int(row["session_id"]),
            "plan": json.loads(str(row["plan_json"])),
            "progress": json.loads(str(row["progress_json"])),
            "summary": (
                json.loads(str(row["summary_json"]))
                if row["summary_json"] is not None
                else None
            ),
            "completion_status": str(row["completion_status"]),
            "updated_at": str(row["updated_at"]),
        }
        if "started_at" in row.keys():
            result["started_at"] = str(row["started_at"])
            result["ended_at"] = (
                str(row["ended_at"]) if row["ended_at"] is not None else None
            )
        return result

    def record_attempt(
        self,
        *,
        learner_id: int,
        learner_slug: str,
        session_id: int,
        domain: str = "math",
        skill: str,
        question_id: str,
        prompt: str,
        expected_answer: str,
        submitted_answer: str,
        correct: bool,
        transcript: str | None = None,
        candidate: str | None = None,
        confidence: float | None = None,
        interpreter_source: str | None = None,
        confirmation: str = "typed",
    ) -> AttemptResult:
        if confirmation not in ("typed", "tap", "voice_echo", "voice_yes"):
            raise ValueError("Unknown answer confirmation")
        if interpreter_source not in (None, "rules", "model"):
            raise ValueError("Unknown interpreter source")
        practiced_at = _utc_now()
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO skills (domain, slug, display_name) VALUES (?, ?, ?)",
                (domain, skill, skill.replace("_", " ").title()),
            )
            skill_row = connection.execute(
                "SELECT id FROM skills WHERE slug = ?", (skill,)
            ).fetchone()
            assert skill_row is not None
            skill_id = int(skill_row["id"])

            progress_row = connection.execute(
                "SELECT attempts, correct_attempts, mastery_score FROM skill_progress WHERE learner_id = ? AND skill_id = ?",
                (learner_id, skill_id),
            ).fetchone()
            old_mastery = float(progress_row["mastery_score"]) if progress_row else 0.0
            mastery = update_mastery(old_mastery, correct)

            connection.execute(
                """
                INSERT INTO skill_progress
                    (learner_id, skill_id, attempts, correct_attempts, mastery_score, last_practiced)
                VALUES (?, ?, 1, ?, ?, ?)
                ON CONFLICT (learner_id, skill_id) DO UPDATE SET
                    attempts = attempts + 1,
                    correct_attempts = correct_attempts + excluded.correct_attempts,
                    mastery_score = excluded.mastery_score,
                    last_practiced = excluded.last_practiced
                """,
                (learner_id, skill_id, int(correct), mastery, practiced_at),
            )
            cursor = connection.execute(
                """
                INSERT INTO attempts
                    (session_id, skill_id, question_id, prompt, expected_answer,
                     submitted_answer, correct, created_at, transcript, candidate,
                     confidence, interpreter_source, confirmation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    skill_id,
                    question_id,
                    prompt,
                    expected_answer,
                    submitted_answer,
                    int(correct),
                    practiced_at,
                    transcript,
                    candidate,
                    float(confidence) if confidence is not None else None,
                    interpreter_source,
                    confirmation,
                ),
            )
            connection.execute(
                """
                UPDATE session_history
                SET attempts = attempts + 1,
                    correct_attempts = correct_attempts + ?
                WHERE id = ?
                """,
                (int(correct), session_id),
            )
            updated = connection.execute(
                """
                SELECT p.attempts, p.correct_attempts, p.mastery_score, p.last_practiced
                FROM skill_progress p WHERE p.learner_id = ? AND p.skill_id = ?
                """,
                (learner_id, skill_id),
            ).fetchone()
            assert updated is not None
            progress = SkillProgress(
                learner_slug=learner_slug,
                skill=skill,
                attempts=int(updated["attempts"]),
                correct_attempts=int(updated["correct_attempts"]),
                mastery_score=float(updated["mastery_score"]),
                last_practiced=str(updated["last_practiced"]),
            )
            return AttemptResult(int(cursor.lastrowid), progress)

    def record_practice_completion(
        self,
        *,
        learner_id: int,
        learner_slug: str,
        session_id: int,
        activity_id: str,
        letter: str,
        confirmation_method: str = "manual",
    ) -> tuple[PracticeCompletion, bool]:
        if confirmation_method != "manual":
            raise ValueError("Only manual ASL confirmation is supported")
        practiced_at = _utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO practice_completions
                    (learner_id, session_id, activity_id, letter,
                     confirmation_method, outcome, practiced_at)
                VALUES (?, ?, ?, ?, ?, 'self_reported', ?)
                """,
                (
                    learner_id,
                    session_id,
                    activity_id,
                    letter,
                    confirmation_method,
                    practiced_at,
                ),
            )
            created = cursor.rowcount == 1
            row = connection.execute(
                """
                SELECT id, session_id, activity_id, letter,
                       confirmation_method, outcome, practiced_at
                FROM practice_completions
                WHERE session_id = ? AND activity_id = ?
                """,
                (session_id, activity_id),
            ).fetchone()
            assert row is not None
        return (
            PracticeCompletion(
                completion_id=int(row["id"]),
                learner_slug=learner_slug,
                session_id=int(row["session_id"]),
                activity_id=str(row["activity_id"]),
                letter=str(row["letter"]),
                confirmation_method=str(row["confirmation_method"]),
                outcome=str(row["outcome"]),
                practiced_at=str(row["practiced_at"]),
            ),
            created,
        )

    def get_progress(self, learner_slug: str) -> list[SkillProgress]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT l.slug AS learner_slug, s.slug AS skill, p.attempts,
                       p.correct_attempts, p.mastery_score, p.last_practiced
                FROM skill_progress p
                JOIN learners l ON l.id = p.learner_id
                JOIN skills s ON s.id = p.skill_id
                WHERE l.slug = ?
                ORDER BY s.slug
                """,
                (learner_slug,),
            ).fetchall()
        return [
            SkillProgress(
                learner_slug=str(row["learner_slug"]),
                skill=str(row["skill"]),
                attempts=int(row["attempts"]),
                correct_attempts=int(row["correct_attempts"]),
                mastery_score=float(row["mastery_score"]),
                last_practiced=str(row["last_practiced"]),
            )
            for row in rows
        ]

    def get_practice_completions(
        self, learner_slug: str
    ) -> list[PracticeCompletion]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT pc.id, l.slug AS learner_slug, pc.session_id,
                       pc.activity_id, pc.letter, pc.confirmation_method,
                       pc.outcome, pc.practiced_at
                FROM practice_completions pc
                JOIN learners l ON l.id = pc.learner_id
                WHERE l.slug = ?
                ORDER BY pc.id
                """,
                (learner_slug,),
            ).fetchall()
        return [
            PracticeCompletion(
                completion_id=int(row["id"]),
                learner_slug=str(row["learner_slug"]),
                session_id=int(row["session_id"]),
                activity_id=str(row["activity_id"]),
                letter=str(row["letter"]),
                confirmation_method=str(row["confirmation_method"]),
                outcome=str(row["outcome"]),
                practiced_at=str(row["practiced_at"]),
            )
            for row in rows
        ]
