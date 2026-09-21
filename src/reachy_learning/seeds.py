"""Per-session curriculum seeds.

Every session gets its own seed so two sessions on the same day do not ask the
same questions in the same order, and the seed is stored with the session so a
parent can replay exactly what a child saw. The seed is derived, never drawn
from the system entropy pool at question time: given the learner's stored salt
and the session id, the same seed comes back every time.

The seed is developer/parent data. It never reaches a child-facing response or
an ESP32 frame, because knowing it would let someone predict the next question.
"""
from __future__ import annotations

import hashlib
import secrets


# The widest seed the mixed plan, the developer API, and SQLite all accept.
MAX_SEED = 2_147_483_647
SALT_BYTES = 8


def new_seed_salt() -> str:
    """A fresh per-learner salt (hex), stored once with the learner profile."""
    return secrets.token_hex(SALT_BYTES)


def derive_session_seed(salt: str, session_id: int) -> int:
    """The curriculum seed for one session: stable, bounded, and not guessable.

    Two learners with the same session number get different seeds because the
    salt differs; the same learner replaying the same session id gets the same
    questions back.
    """
    if not isinstance(session_id, int) or isinstance(session_id, bool) or session_id < 0:
        raise ValueError("Session id must be a non-negative integer")
    digest = hashlib.blake2b(
        f"{salt}:{session_id}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big") % (MAX_SEED + 1)


__all__ = ["MAX_SEED", "SALT_BYTES", "derive_session_seed", "new_seed_salt"]
