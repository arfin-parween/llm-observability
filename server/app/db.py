"""SQLite storage. One file, no setup; swap for Postgres when traffic grows."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(os.environ.get("LLMOBS_DB", Path(__file__).resolve().parent.parent / "llmobs.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY,
    name TEXT,
    project TEXT,
    user_id TEXT,
    session_id TEXT,
    tags TEXT,
    metadata TEXT,
    started_at REAL,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS spans (
    id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    parent_id TEXT,
    name TEXT,
    kind TEXT,
    project TEXT,
    model TEXT,
    started_at REAL,
    latency_ms REAL,
    ttft_ms REAL,
    streaming INTEGER,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    speed TEXT,
    cost_usd REAL,
    stop_reason TEXT,
    status TEXT,
    error_type TEXT,
    error_message TEXT,
    http_status INTEGER,
    request_id TEXT,
    prompt_version TEXT,
    user_id TEXT,
    metadata TEXT,
    request TEXT,
    response TEXT,
    output TEXT,
    synthetic INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_spans_started ON spans(started_at);
CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans(trace_id);
CREATE INDEX IF NOT EXISTS idx_spans_project ON spans(project, started_at);
CREATE TABLE IF NOT EXISTS evals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    span_id TEXT NOT NULL,
    criterion TEXT NOT NULL,
    score REAL,
    reasoning TEXT,
    judge_model TEXT,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_evals_span ON evals(span_id);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    span_id TEXT NOT NULL,
    score INTEGER NOT NULL,
    comment TEXT,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_feedback_span ON feedback(span_id);
CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    project TEXT,                 -- NULL = all projects
    period TEXT NOT NULL,         -- 'daily' | 'monthly' (UTC)
    limit_usd REAL NOT NULL,
    thresholds TEXT NOT NULL,     -- JSON list of percentages, e.g. [50, 80, 100]
    webhook_url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    budget_id INTEGER NOT NULL,
    period_start REAL NOT NULL,
    threshold INTEGER NOT NULL,
    spend_usd REAL,
    limit_usd REAL,
    message TEXT,
    fired_at REAL,
    delivery TEXT,                -- 'sent' | 'failed' | 'no webhook'
    delivery_error TEXT,
    UNIQUE (budget_id, period_start, threshold)
);
"""

_local = threading.local()


def _conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        _local.conn = c
    return c


def init() -> None:
    _conn().executescript(SCHEMA)


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    c = _conn()
    try:
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise


def query(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in _conn().execute(sql, params).fetchall()]


def j(v: Any) -> str | None:
    return None if v is None else json.dumps(v, default=str)


def unj(v: str | None) -> Any:
    return None if v is None else json.loads(v)


SPAN_COLUMNS = [
    "id", "trace_id", "parent_id", "name", "kind", "project", "model", "started_at", "latency_ms",
    "ttft_ms", "streaming", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "speed", "cost_usd", "stop_reason", "status", "error_type", "error_message", "http_status",
    "request_id", "prompt_version", "user_id", "metadata", "request", "response", "output", "synthetic",
]
JSON_COLUMNS = {"metadata", "request", "response"}


def insert_spans(spans: list[dict[str, Any]]) -> int:
    placeholders = ",".join("?" * len(SPAN_COLUMNS))
    with tx() as c:
        for s in spans:
            meta = s.get("metadata") or {}
            tmeta = s.get("trace_metadata") or {}
            s["synthetic"] = 1 if (meta.get("synthetic") or tmeta.get("synthetic")) else 0
            s["streaming"] = 1 if s.get("streaming") else 0
            s.setdefault("project", "default")
            s.setdefault("status", "ok")
            row = [j(s.get(k)) if k in JSON_COLUMNS else s.get(k) for k in SPAN_COLUMNS]
            c.execute(f"INSERT OR REPLACE INTO spans ({','.join(SPAN_COLUMNS)}) VALUES ({placeholders})", row)

            start = s.get("started_at") or 0
            end = start + (s.get("latency_ms") or 0) / 1000
            c.execute(
                "INSERT OR IGNORE INTO traces (id, name, project, user_id, session_id, tags, metadata, started_at, ended_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (s["trace_id"], s.get("trace_name"), s["project"], s.get("user_id"), s.get("session_id"),
                 j(s.get("tags") or []), j(tmeta), start, end),
            )
            c.execute(
                "UPDATE traces SET started_at = MIN(started_at, ?), ended_at = MAX(ended_at, ?),"
                " user_id = COALESCE(user_id, ?) WHERE id = ?",
                (start, end, s.get("user_id"), s["trace_id"]),
            )
    return len(spans)


def decode_span(row: dict[str, Any]) -> dict[str, Any]:
    for k in JSON_COLUMNS:
        if k in row:
            row[k] = unj(row[k])
    if "streaming" in row:
        row["streaming"] = bool(row["streaming"])
    return row
