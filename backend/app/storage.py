"""SQLite storage for feedback (likes and dislikes).

The database file is data/curator.db inside the container; docker compose
mounts ./data there, so it survives restarts. One row per topic: saving the
same topic again (any capitalisation) overwrites it.
"""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

DB_PATH = Path(os.environ.get("CURATOR_DB", "data/curator.db"))


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS feedback (
               topic      TEXT PRIMARY KEY COLLATE NOCASE,
               liked      INTEGER NOT NULL,
               updated_at TEXT NOT NULL
           )"""
    )
    return conn


def save_feedback(topic: str, liked: bool) -> None:
    with closing(_connect()) as conn, conn:  # second `conn` commits the transaction
        conn.execute(
            """INSERT INTO feedback (topic, liked, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(topic) DO UPDATE SET liked = excluded.liked,
                                                updated_at = excluded.updated_at""",
            (topic, int(liked), datetime.now(UTC).isoformat()),
        )


def load_feedback() -> tuple[list[str], list[str]]:
    """Return (likes, dislikes), oldest first."""
    with closing(_connect()) as conn:
        rows = conn.execute("SELECT topic, liked FROM feedback ORDER BY updated_at").fetchall()
    return [t for t, liked in rows if liked], [t for t, liked in rows if not liked]
