"""SQLite storage for meals, classes, personal events, chat history and settings."""

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

DB_PATH = Path(__file__).parent / "assistant.db"

# Set only in demo mode, to the current visitor's own database. A ContextVar
# because Streamlit runs each visitor in a separate thread.
session_path: ContextVar[Path | None] = ContextVar("session_path", default=None)


@contextmanager
def get_conn():
    """Open a connection, commit on success, always close."""
    conn = sqlite3.connect(session_path.get() or DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meals (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                eaten_on    TEXT NOT NULL,          -- YYYY-MM-DD
                description TEXT NOT NULL,
                calories    INTEGER NOT NULL,
                protein_g   REAL NOT NULL,
                created_at  TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS classes (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                day         TEXT NOT NULL,          -- Monday..Sunday
                start_time  TEXT NOT NULL,          -- HH:MM
                end_time    TEXT NOT NULL,          -- HH:MM
                module      TEXT NOT NULL,
                location    TEXT
            );

            -- Dated timetable events synced from the university .ics feed.
            -- Future events are replaced on every sync; past ones are kept.
            -- Manual weekly classes live in `classes`.
            DROP TABLE IF EXISTS timetable_events;  -- old layout, replaced by events
            CREATE TABLE IF NOT EXISTS events (
                uid         TEXT PRIMARY KEY,       -- UID from the .ics file
                start_at    TEXT NOT NULL,          -- YYYY-MM-DDTHH:MM (UK time)
                end_at      TEXT NOT NULL,          -- YYYY-MM-DDTHH:MM (UK time)
                module      TEXT NOT NULL,          -- e.g. 'CS258 Database Systems'
                type        TEXT,                   -- lecture / seminar / lab / NULL
                location    TEXT
            );
            CREATE INDEX IF NOT EXISTS events_start ON events (start_at);

            -- One-off personal plans (dentist, interview...). Kept apart from
            -- `events` because sync_timetable replaces future rows there.
            CREATE TABLE IF NOT EXISTS personal_events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                date        TEXT NOT NULL,          -- YYYY-MM-DD
                start_time  TEXT NOT NULL,          -- HH:MM
                end_time    TEXT NOT NULL,          -- HH:MM
                location    TEXT
            );
            CREATE INDEX IF NOT EXISTS personal_events_date ON personal_events (date);

            -- Chat history in the API's message format (see history.py).
            CREATE TABLE IF NOT EXISTS messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                role        TEXT NOT NULL,          -- user / assistant
                content     TEXT NOT NULL,          -- JSON list of content blocks
                created_at  TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
