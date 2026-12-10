"""Trace and span context: groups several LLM calls (an agent run, a RAG
pipeline) into one trace with a parent/child span tree."""

from __future__ import annotations

import contextvars
import time
import traceback
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from . import config
from .exporter import get_exporter


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class TraceContext:
    id: str
    name: str
    user_id: str | None = None
    session_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)


_current_trace: contextvars.ContextVar[TraceContext | None] = contextvars.ContextVar("llmobs_trace", default=None)
_current_span: contextvars.ContextVar[str | None] = contextvars.ContextVar("llmobs_span", default=None)


def current_trace() -> TraceContext | None:
    return _current_trace.get()


def current_span_id() -> str | None:
    return _current_span.get()


@contextmanager
def trace(
    name: str,
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    tags: list[str] | None = None,
) -> Iterator[TraceContext]:
    """Group every LLM call made inside this block into one trace.

    with llmobs.trace("answer-question", user_id="u_42"):
        ...
    """
    ctx = TraceContext(new_id(), name, user_id, session_id, metadata or {}, tags or [])
    token = _current_trace.set(ctx)
    try:
        yield ctx
    finally:
        _current_trace.reset(token)


@contextmanager
def span(name: str, *, kind: str = "step", metadata: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """A non-LLM step inside a trace (retrieval, tool call, parsing...).

    LLM calls made inside it become its children in the trace view.
    """
    owns_trace = _current_trace.get() is None
    trace_token = _current_trace.set(TraceContext(new_id(), name)) if owns_trace else None
    record: dict[str, Any] = {"metadata": dict(metadata or {})}
    span_id = new_id()
    parent = _current_span.get()
    token = _current_span.set(span_id)
    start = time.time()
    status, err_type, err_msg = "ok", None, None
    try:
        yield record
    except BaseException as e:
        status, err_type, err_msg = "error", type(e).__name__, "".join(traceback.format_exception_only(e)).strip()
        raise
    finally:
        _current_span.reset(token)
        emit(
            {
                "id": span_id,
                "parent_id": parent,
                "name": name,
                "kind": kind,
                "started_at": start,
                "latency_ms": (time.time() - start) * 1000,
                "status": status,
                "error_type": err_type,
                "error_message": err_msg,
                "metadata": record["metadata"],
                "output": record.get("output"),
            }
        )
        if trace_token is not None:
            _current_trace.reset(trace_token)


def emit(span_record: dict[str, Any]) -> None:
    """Attach trace info and hand the span to the exporter."""
    t = _current_trace.get()
    if t is None:  # a lone LLM call is its own one-span trace
        t = TraceContext(new_id(), span_record.get("name") or "llm-call")
    span_record.setdefault("project", config.project)
    span_record["trace_id"] = t.id
    span_record["trace_name"] = t.name
    span_record["user_id"] = span_record.get("user_id") or t.user_id
    span_record["session_id"] = t.session_id
    span_record["tags"] = t.tags
    span_record["trace_metadata"] = t.metadata
    get_exporter().submit(span_record)
