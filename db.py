"""SQLite storage for meals, classes and settings."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).parent / "assistant.db"


@contextmanager
def get_conn():
    """Open a connection, commit on success, always close."""
    conn = sqlite3.connect(DB_PATH)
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

            -- Dated sessions imported from the university .ics feed.
            -- Replaced wholesale on every import; manual classes live in `classes`.
            CREATE TABLE IF NOT EXISTS timetable_events (
                uid         TEXT PRIMARY KEY,       -- UID from the .ics file
                on_date     TEXT NOT NULL,          -- YYYY-MM-DD (UK time)
                start_time  TEXT NOT NULL,          -- HH:MM
                end_time    TEXT NOT NULL,          -- HH:MM
                module      TEXT NOT NULL,
                location    TEXT
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
