"""Instrument an Anthropic client so every Messages API call is recorded.

    import anthropic, llmobs
    client = llmobs.instrument(anthropic.Anthropic(), project="support-bot")

Covers `messages.create` (plain and `stream=True`) and `messages.stream`, on
both `Anthropic` and `AsyncAnthropic`. Per call you may pass these extra
keyword arguments, which are removed before the request is sent:

    llmobs_name="classify-ticket", llmobs_prompt_version="v3",
    llmobs_metadata={"customer": "acme"}, llmobs_user_id="u_42"
"""

from __future__ import annotations

import functools
import time
from typing import Any

from . import config
from .context import current_span_id, emit, new_id
from .pricing import compute_cost

_EXTRA_KWARGS = ("llmobs_name", "llmobs_prompt_version", "llmobs_metadata", "llmobs_user_id")


# ---------------------------------------------------------------- helpers

def _to_plain(o: Any) -> Any:
    if hasattr(o, "model_dump"):
        return o.model_dump(mode="json", exclude_none=True)
    if isinstance(o, dict):
        return {k: _to_plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_to_plain(v) for v in o]
    return o


def _sanitize(o: Any) -> Any:
    """Drop base64 payloads and truncate long strings so stored rows stay small."""
    if isinstance(o, dict):
        if o.get("type") == "base64" and isinstance(o.get("data"), str):
            return {**o, "data": f"<base64 {len(o['data'])} chars omitted>"}
        return {k: _sanitize(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_sanitize(v) for v in o]
    if isinstance(o, str) and len(o) > config.max_field_chars:
        return o[: config.max_field_chars] + f"... <{len(o) - config.max_field_chars} chars truncated>"
    return o


def _request_payload(kwargs: dict[str, Any]) -> dict[str, Any]:
    params = {
        k: _to_plain(v)
        for k, v in kwargs.items()
        if k not in ("messages", "system", "tools", "extra_headers", "extra_body", "timeout")
    }
    payload: dict[str, Any] = {"params": params}
    if kwargs.get("tools"):
        payload["tools"] = [t.get("name") if isinstance(t, dict) else str(t) for t in kwargs["tools"]]
    if config.capture_content:
        payload["system"] = _sanitize(_to_plain(kwargs.get("system")))
        payload["messages"] = _sanitize(_to_plain(kwargs.get("messages")))
    return payload


def _usage_fields(usage: dict[str, Any]) -> dict[str, Any]:
    cc = usage.get("cache_creation") or {}
    write_total = usage.get("cache_creation_input_tokens") or 0
    w1h = cc.get("ephemeral_1h_input_tokens") or 0
    w5m = cc.get("ephemeral_5m_input_tokens")
    if w5m is None:
        w5m = max(write_total - w1h, 0)
    return {
        "input_tokens": usage.get("input_tokens") or 0,
        "output_tokens": usage.get("output_tokens") or 0,
        "cache_read_tokens": usage.get("cache_read_input_tokens") or 0,
        "cache_write_tokens": write_total,
        "_w5m": w5m,
        "_w1h": w1h,
        "speed": usage.get("speed"),
    }


def _error_fields(e: BaseException) -> dict[str, Any]:
    err_type = type(e).__name__
    body = getattr(e, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err_type = body["error"].get("type") or err_type
    return {
        "status": "error",
        "error_type": err_type,
        "error_message": str(getattr(e, "message", None) or e)[:2000],
        "http_status": getattr(e, "status_code", None),
        "request_id": getattr(e, "request_id", None),
    }


# ---------------------------------------------------------------- recorder

class _Recorder:
    """Collects one call's timing, usage and output, then emits a span."""

    def __init__(self, kwargs: dict[str, Any], extras: dict[str, Any], defaults: dict[str, Any], streaming: bool):
        self.kwargs = kwargs
        self.extras = extras
        self.defaults = defaults
        self.streaming = streaming
        self.span_id = new_id()
        self.parent_id = current_span_id()
        self.started_at = time.time()
        self._t0 = time.perf_counter()
        self.ttft_ms: float | None = None
        self.done = False
        # raw-stream accumulation
        self.model = kwargs.get("model")
        self.usage: dict[str, Any] = {}
        self.stop_reason: str | None = None
        self.text_parts: list[str] = []
        self.tool_calls: list[str] = []
        self.request_id: str | None = None

    def mark_first_token(self) -> None:
        if self.ttft_ms is None:
            self.ttft_ms = (time.perf_counter() - self._t0) * 1000

    def on_event(self, ev: Any) -> None:
        if getattr(ev, "type", None) == "content_block_delta":
            self.mark_first_token()

    def on_raw_event(self, ev: Any) -> None:
        t = getattr(ev, "type", None)
        if t == "message_start":
            self.model = ev.message.model or self.model
            self.usage.update({k: v for k, v in _to_plain(ev.message.usage).items() if v is not None})
        elif t == "content_block_start" and getattr(ev.content_block, "type", None) == "tool_use":
            self.tool_calls.append(ev.content_block.name)
        elif t == "content_block_delta":
            self.mark_first_token()
            if getattr(ev.delta, "type", None) == "text_delta":
                self.text_parts.append(ev.delta.text)
        elif t == "message_delta":
            self.stop_reason = getattr(ev.delta, "stop_reason", None) or self.stop_reason
            if ev.usage is not None:
                self.usage.update({k: v for k, v in _to_plain(ev.usage).items() if v is not None})

    def finish(self, message: Any = None, error: BaseException | None = None) -> None:
        if self.done:
            return
        self.done = True
        latency_ms = (time.perf_counter() - self._t0) * 1000

        output_text: str | None
        response_blocks: Any = None
        if message is not None:
            self.model = getattr(message, "model", None) or self.model
            self.stop_reason = getattr(message, "stop_reason", None)
            self.usage = _to_plain(message.usage) if message.usage is not None else {}
            self.request_id = getattr(message, "_request_id", None)
            blocks = _to_plain(message.content) or []
            output_text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            self.tool_calls = [b.get("name") for b in blocks if b.get("type") == "tool_use"]
            response_blocks = _sanitize(blocks)
        else:
            output_text = "".join(self.text_parts) or None

        u = _usage_fields(self.usage)
        cost = compute_cost(
            self.model, u["input_tokens"], u["output_tokens"], u["cache_read_tokens"], u["_w5m"], u["_w1h"], u["speed"]
        )

        span: dict[str, Any] = {
            "id": self.span_id,
            "parent_id": self.parent_id,
            "name": self.extras.get("llmobs_name") or self.defaults.get("name") or "messages.create",
            "kind": "llm",
            "project": self.defaults.get("project") or config.project,
            "model": self.model,
            "started_at": self.started_at,
            "latency_ms": latency_ms,
            "ttft_ms": self.ttft_ms,
            "streaming": self.streaming,
            "input_tokens": u["input_tokens"],
            "output_tokens": u["output_tokens"],
            "cache_read_tokens": u["cache_read_tokens"],
            "cache_write_tokens": u["cache_write_tokens"],
            "speed": u["speed"],
            "cost_usd": cost,
            "stop_reason": self.stop_reason,
            "status": "refusal" if self.stop_reason == "refusal" else "ok",
            "request_id": self.request_id,
            "prompt_version": self.extras.get("llmobs_prompt_version") or self.defaults.get("prompt_version"),
            "user_id": self.extras.get("llmobs_user_id"),
            "metadata": {**self.defaults.get("metadata", {}), **(self.extras.get("llmobs_metadata") or {}),
                         **({"tool_calls": self.tool_calls} if self.tool_calls else {})},
            "request": _request_payload(self.kwargs),
            "response": response_blocks if config.capture_content else None,
            "output": _sanitize(output_text) if config.capture_content else None,
        }
        if error is not None:
            span.update(_error_fields(error))
        emit(span)


def _split_kwargs(kwargs: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    extras = {k: kwargs.pop(k) for k in _EXTRA_KWARGS if k in kwargs}
    return kwargs, extras


# ---------------------------------------------------------------- sync proxies

class _StreamProxy:
    """Wraps a MessageStream so iteration timestamps the first token."""

    def __init__(self, stream: Any, rec: _Recorder):
        self._stream, self._rec = stream, rec

    def __iter__(self):
        for ev in self._stream:
            self._rec.on_event(ev)
            yield ev

    @property
    def text_stream(self):
        for ev in self:
            if ev.type == "content_block_delta" and getattr(ev.delta, "type", None) == "text_delta":
                yield ev.delta.text

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class _StreamManagerProxy:
    def __init__(self, open_fn, kwargs, extras, defaults):
        self._open, self._kwargs, self._extras, self._defaults = open_fn, kwargs, extras, defaults

    def __enter__(self):
        self._rec = _Recorder(self._kwargs, self._extras, self._defaults, streaming=True)
        self._mgr = self._open(**self._kwargs)
        try:
            self._stream = self._mgr.__enter__()
        except BaseException as e:
            self._rec.finish(error=e)
            raise
        return _StreamProxy(self._stream, self._rec)

    def __exit__(self, et, ev, tb):
        msg, err = None, ev
        if et is None:
            try:
                msg = self._stream.get_final_message()
            except BaseException as e:  # noqa: BLE001
                err = e
        try:
            return self._mgr.__exit__(et, ev, tb)
        finally:
            self._rec.finish(message=msg, error=err)


class _RawStreamProxy:
    """Wraps the iterator returned by messages.create(stream=True)."""

    def __init__(self, stream: Any, rec: _Recorder):
        self._stream, self._rec = stream, rec

    def __iter__(self):
        try:
            for ev in self._stream:
                self._rec.on_raw_event(ev)
                yield ev
        except BaseException as e:
            self._rec.finish(error=e)
            raise
        self._rec.finish()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self._stream.close()
        finally:
            self._rec.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


# ---------------------------------------------------------------- async proxies

class _AsyncStreamProxy:
    def __init__(self, stream: Any, rec: _Recorder):
        self._stream, self._rec = stream, rec

    async def __aiter__(self):
        async for ev in self._stream:
            self._rec.on_event(ev)
            yield ev

    @property
    async def text_stream(self):
        async for ev in self:
            if ev.type == "content_block_delta" and getattr(ev.delta, "type", None) == "text_delta":
                yield ev.delta.text

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class _AsyncStreamManagerProxy:
    def __init__(self, open_fn, kwargs, extras, defaults):
        self._open, self._kwargs, self._extras, self._defaults = open_fn, kwargs, extras, defaults

    async def __aenter__(self):
        self._rec = _Recorder(self._kwargs, self._extras, self._defaults, streaming=True)
        self._mgr = self._open(**self._kwargs)
        try:
            self._stream = await self._mgr.__aenter__()
        except BaseException as e:
            self._rec.finish(error=e)
            raise
        return _AsyncStreamProxy(self._stream, self._rec)

    async def __aexit__(self, et, ev, tb):
        msg, err = None, ev
        if et is None:
            try:
                msg = await self._stream.get_final_message()
            except BaseException as e:  # noqa: BLE001
                err = e
        try:
            return await self._mgr.__aexit__(et, ev, tb)
        finally:
            self._rec.finish(message=msg, error=err)


class _AsyncRawStreamProxy:
    def __init__(self, stream: Any, rec: _Recorder):
        self._stream, self._rec = stream, rec

    async def __aiter__(self):
        try:
            async for ev in self._stream:
                self._rec.on_raw_event(ev)
                yield ev
        except BaseException as e:
            self._rec.finish(error=e)
            raise
        self._rec.finish()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        try:
            await self._stream.close()
        finally:
            self._rec.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


# ---------------------------------------------------------------- entry point

def instrument(
    client: Any,
    *,
    project: str | None = None,
    prompt_version: str | None = None,
    name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Any:
    """Patch `client.messages` in place and return the client."""
    messages = client.messages
    if getattr(messages, "_llmobs_instrumented", False):
        return client
    defaults = {"project": project, "prompt_version": prompt_version, "name": name, "metadata": metadata or {}}
    orig_create, orig_stream = messages.create, messages.stream
    is_async = type(client).__name__.startswith("Async")

    if is_async:

        @functools.wraps(orig_create)
        async def create(*args, **kwargs):
            kwargs, extras = _split_kwargs(kwargs)
            rec = _Recorder(kwargs, extras, defaults, streaming=bool(kwargs.get("stream")))
            try:
                result = await orig_create(*args, **kwargs)
            except BaseException as e:
                rec.finish(error=e)
                raise
            if kwargs.get("stream"):
                return _AsyncRawStreamProxy(result, rec)
            rec.finish(message=result)
            return result

    else:

        @functools.wraps(orig_create)
        def create(*args, **kwargs):
            kwargs, extras = _split_kwargs(kwargs)
            rec = _Recorder(kwargs, extras, defaults, streaming=bool(kwargs.get("stream")))
            try:
                result = orig_create(*args, **kwargs)
            except BaseException as e:
                rec.finish(error=e)
                raise
            if kwargs.get("stream"):
                return _RawStreamProxy(result, rec)
            rec.finish(message=result)
            return result

    @functools.wraps(orig_stream)
    def stream(**kwargs):
        kwargs, extras = _split_kwargs(kwargs)
        proxy = _AsyncStreamManagerProxy if is_async else _StreamManagerProxy
        return proxy(orig_stream, kwargs, extras, defaults)

    messages.create = create
    messages.stream = stream
    messages._llmobs_instrumented = True
    return client
