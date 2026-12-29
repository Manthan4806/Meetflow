
import os
import sqlite3
from contextlib import contextmanager

from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "meetings.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    hashed_password TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Workspace management
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workspace_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id)
        ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id)
        ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    joined_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS workspace_invitations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id)
        ON DELETE CASCADE,
    email TEXT NOT NULL COLLATE NOCASE,
    invited_by INTEGER NOT NULL REFERENCES users(id),
    token TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT NOT NULL,
    accepted_at TEXT
);

CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    title TEXT NOT NULL,
    transcript TEXT NOT NULL,
    summary TEXT DEFAULT '',
    decisions TEXT DEFAULT '[]',
    discussion_points TEXT DEFAULT '[]',
    risks TEXT DEFAULT '[]',
    deadlines TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    audio_file TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    owner TEXT DEFAULT 'Unassigned',
    due_date TEXT,
    priority TEXT DEFAULT 'medium',
    status TEXT DEFAULT 'todo',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    approval TEXT DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS task_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    comment TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audio_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    title TEXT NOT NULL,
    transcript TEXT NOT NULL,
    audio_file TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


@contextmanager
def get_conn():
    conn = sqlite3.connect(os.getenv("DB_PATH", DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)

        # Upgrade databases created by earlier versions.
        _add_column(conn, "meetings", "audio_file", "TEXT")
        _add_column(
            conn,
            "meetings",
            "user_id",
            "INTEGER REFERENCES users(id)"
        )

        # Improved AI meeting summary fields.
        _add_column(
            conn,
            "meetings",
            "discussion_points",
            "TEXT DEFAULT '[]'"
        )
        _add_column(
            conn,
            "meetings",
            "risks",
            "TEXT DEFAULT '[]'"
        )
        _add_column(
            conn,
            "meetings",
            "deadlines",
            "TEXT DEFAULT '[]'"
        )

        _add_column(
            conn,
            "audio_drafts",
            "user_id",
            "INTEGER REFERENCES users(id)"
        )

        # Task approval migration.
        _add_column(
            conn,
            "tasks",
            "approval",
            "TEXT DEFAULT 'pending'"
        )

        # Smart task assignment fields.
        _add_column(conn, "tasks", "suggested_owner", "TEXT")
        _add_column(conn, "tasks", "assignment_reason", "TEXT")
        _add_column(
            conn,
            "tasks",
            "assignment_status",
            "TEXT DEFAULT 'pending'"
        )

        # Workspace collaboration fields.
        _add_column(
            conn,
            "meetings",
            "workspace_id",
            "INTEGER REFERENCES workspaces(id)"
        )

        _add_column(
            conn,
            "tasks",
            "assigned_to_user_id",
            "INTEGER REFERENCES users(id)"
        )

        # Database indexes.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_meetings_user "
            "ON meetings(user_id)"
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audio_drafts_user "
            "ON audio_drafts(user_id)"
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_workspace_members_user "
            "ON workspace_members(user_id)"
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_workspace_members_workspace "
            "ON workspace_members(workspace_id)"
        )


def _add_column(conn, table: str, column: str, spec: str) -> bool:
    columns = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})")
    }

    if column in columns:
        return False

    conn.execute(
        f"ALTER TABLE {table} ADD COLUMN {column} {spec}"
    )
    return True
