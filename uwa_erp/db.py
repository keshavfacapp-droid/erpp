"""SQLite storage layer (standard library only)."""
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin','hod','faculty','coordinator')),
    campus        TEXT NOT NULL DEFAULT 'All',
    email         TEXT,
    department    TEXT
);

CREATE TABLE IF NOT EXISTS rooms (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL,
    campus    TEXT NOT NULL CHECK (campus IN ('Mumbai','Chennai')),
    building  TEXT,
    capacity  INTEGER,
    UNIQUE (name, campus)
);

CREATE TABLE IF NOT EXISTS courses (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT NOT NULL,
    name       TEXT NOT NULL,
    campus     TEXT NOT NULL CHECK (campus IN ('Mumbai','Chennai')),
    faculty_id INTEGER REFERENCES users(id),
    UNIQUE (code, campus)
);

CREATE TABLE IF NOT EXISTS students (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    student_no  TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL,
    campus      TEXT NOT NULL CHECK (campus IN ('Mumbai','Chennai')),
    email       TEXT,
    program     TEXT
);

CREATE TABLE IF NOT EXISTS enrollments (
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    course_id   INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    PRIMARY KEY (student_id, course_id)
);
CREATE INDEX IF NOT EXISTS ix_enroll_course ON enrollments(course_id);

-- One row per class meeting (a weekly course has one row per week).
CREATE TABLE IF NOT EXISTS class_sessions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id      INTEGER NOT NULL REFERENCES courses(id),
    room_id        INTEGER NOT NULL REFERENCES rooms(id),
    faculty_id     INTEGER NOT NULL REFERENCES users(id),
    start          TEXT NOT NULL,   -- local time, ISO 'YYYY-MM-DDTHH:MM'
    end            TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'scheduled'
                   CHECK (status IN ('scheduled','rescheduled','cancelled')),
    notes          TEXT,
    reminder_sent  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_sessions_start ON class_sessions(start);

-- Academic calendar entries and holidays.
CREATE TABLE IF NOT EXISTS calendar_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    start_date  TEXT NOT NULL,      -- 'YYYY-MM-DD'
    end_date    TEXT NOT NULL,      -- inclusive
    type        TEXT NOT NULL CHECK (type IN ('academic','exam','holiday')),
    campus      TEXT NOT NULL DEFAULT 'All',
    description TEXT,
    UNIQUE (title, start_date, campus)
);

-- Club coordinators asking a faculty member for time.
CREATE TABLE IF NOT EXISTS time_requests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    coordinator_id INTEGER NOT NULL REFERENCES users(id),
    faculty_id     INTEGER NOT NULL REFERENCES users(id),
    club_name      TEXT NOT NULL,
    purpose        TEXT NOT NULL,
    start          TEXT NOT NULL,
    end            TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','approved','declined','withdrawn')),
    response_note  TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    title      TEXT NOT NULL,
    body       TEXT,
    link       TEXT,
    created_at TEXT NOT NULL,
    is_read    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, is_read);

-- Reminders scheduled for the future; delivered as notifications (and e-mail
-- when SMTP is configured) by the background scheduler.
CREATE TABLE IF NOT EXISTS reminders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by    INTEGER NOT NULL REFERENCES users(id),
    title         TEXT NOT NULL,
    body          TEXT,
    remind_at     TEXT NOT NULL,
    target_type   TEXT NOT NULL CHECK (target_type IN ('self','user','role','campus','all')),
    target_value  TEXT,
    sent          INTEGER NOT NULL DEFAULT 0
);
"""


def connect(path):
    conn = sqlite3.connect(path, detect_types=0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def rows(cursor):
    return [dict(r) for r in cursor.fetchall()]
