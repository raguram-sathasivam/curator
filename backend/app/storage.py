"""SQLite storage: feedback (likes and dislikes) and the last finished run.

The database file is data/curator.db inside the container; docker compose
mounts ./data there, so it survives restarts.

feedback: one row per topic; saving the same topic again (any
          capitalisation) overwrites it.
last_run: a single row with the last run that published a feed (all its
          events as JSON), so the panel can show it again after reopening.
"""

import json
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
    conn.execute(
        """CREATE TABLE IF NOT EXISTS last_run (
               id          INTEGER PRIMARY KEY CHECK (id = 1),
               finished_at TEXT NOT NULL,
               events      TEXT NOT NULL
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


def load_votes() -> dict[str, bool]:
    """Return {topic: liked} for every saved topic."""
    with closing(_connect()) as conn:
        rows = conn.execute("SELECT topic, liked FROM feedback").fetchall()
    return {topic: bool(liked) for topic, liked in rows}


def save_last_run(events: list[dict]) -> None:
    """Replace the stored run with this one."""
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO last_run (id, finished_at, events) VALUES (1, ?, ?)",
            (datetime.now(UTC).isoformat(), json.dumps(events, ensure_ascii=False)),
        )


def load_last_run() -> dict | None:
    """Return {"finished_at": ..., "events": [...]} or None if there's no run yet."""
    with closing(_connect()) as conn:
        row = conn.execute("SELECT finished_at, events FROM last_run WHERE id = 1").fetchone()
    if row is None:
        return None
    return {"finished_at": row[0], "events": json.loads(row[1])}
