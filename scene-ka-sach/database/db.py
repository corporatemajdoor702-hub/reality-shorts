"""Thin SQLite helper. One connection per call site; WAL mode for concurrent dashboard reads."""
from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from core.config import db_path

SCHEMA = Path(__file__).with_name("schema.sql")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


MIGRATIONS = [("topics", "search_query", "TEXT"), ("topics", "avoid_json", "TEXT")]


def init() -> None:
    with connect() as c:
        c.executescript(SCHEMA.read_text(encoding="utf-8"))
        for table, col, typ in MIGRATIONS:
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def q(sql: str, params=()) -> list[dict]:
    with tx() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params=()) -> dict | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params=()) -> int:
    with tx() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


def event(level: str, source: str, message: str, ref: str | None = None) -> None:
    ex("INSERT INTO events(level,source,message,ref) VALUES(?,?,?,?)", (level, source, message[:2000], ref))


def jdump(o) -> str:
    return json.dumps(o, ensure_ascii=False)
