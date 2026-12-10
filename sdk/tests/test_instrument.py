"""Offline tests: a mocked HTTP transport stands in for the Anthropic API and
the exporter is replaced with an in-memory list."""

from __future__ import annotations

import asyncio
import json

import anthropic
import httpx2 as httpx
import pytest

import llmobs
from llmobs import context

MESSAGE = {
    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
    "content": [{"type": "text", "text": "Paris."}],
    "stop_reason": "end_turn", "stop_sequence": None,
    "usage": {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 5000,
              "cache_creation_input_tokens": 0},
}


def sse() -> bytes:
    events = [
        ("message_start", {"type": "message_start", "message": {**MESSAGE, "content": [], "stop_reason": None,
                                                                "usage": {**MESSAGE["usage"], "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Par"}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "is."}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                           "usage": {"output_tokens": 200}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


def handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    if body["messages"][0]["content"] == "fail":
        return httpx.Response(429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
    if body.get("stream"):
        return httpx.Response(200, content=sse(), headers={"content-type": "text/event-stream"})
    return httpx.Response(200, json=MESSAGE, headers={"request-id": "req_123"})


@pytest.fixture
def captured(monkeypatch):
    spans: list[dict] = []

    class Mem:
        def submit(self, s):
            spans.append(s)

    monkeypatch.setattr(context, "get_exporter", lambda: Mem())
    return spans


def make_client():
    return llmobs.instrument(
        anthropic.Anthropic(api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler))),
        project="tests", prompt_version="v1",
    )


def make_async_client():
    async def ahandler(request):
        return handler(request)

    return llmobs.instrument(
        anthropic.AsyncAnthropic(api_key="test", max_retries=0,
                                 http_client=httpx.AsyncClient(transport=httpx.MockTransport(ahandler))),
        project="tests",
    )


MSGS = [{"role": "user", "content": "Capital of France?"}]
# 1000*4 + 200*20 + 5000*0.20 = 9000 per MTok -> $0.009
EXPECTED_COST = 0.009


def test_create(captured):
    client = make_client()
    msg = client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=MSGS,
                                 llmobs_name="qa", llmobs_metadata={"k": "v"})
    assert msg.content[0].text == "Paris."
    (s,) = captured
    assert s["name"] == "qa" and s["project"] == "tests" and s["prompt_version"] == "v1"
    assert s["input_tokens"] == 1000 and s["output_tokens"] == 200 and s["cache_read_tokens"] == 5000
    assert s["cost_usd"] == pytest.approx(EXPECTED_COST)
    assert s["output"] == "Paris." and s["status"] == "ok" and s["metadata"]["k"] == "v"
    assert s["request"]["messages"][0]["content"] == "Capital of France?"
    assert s["request_id"] == "req_123" and s["ttft_ms"] is None


def test_stream_helper(captured):
    client = make_client()
    with client.messages.stream(model="claude-opus-5-5", max_tokens=100, messages=MSGS) as stream:
        text = "".join(stream.text_stream)
    assert text == "Paris."
    (s,) = captured
    assert s["streaming"] and s["ttft_ms"] is not None and s["ttft_ms"] <= s["latency_ms"]
    assert s["output_tokens"] == 200 and s["cost_usd"] == pytest.approx(EXPECTED_COST)


def test_raw_stream(captured):
    client = make_client()
    out = ""
    for ev in client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=MSGS, stream=True):
        if ev.type == "content_block_delta":
            out += ev.delta.text
    assert out == "Paris."
    (s,) = captured
    assert s["output"] == "Paris." and s["ttft_ms"] is not None
    assert s["input_tokens"] == 1000 and s["output_tokens"] == 200 and s["stop_reason"] == "end_turn"


def test_error(captured):
    client = make_client()
    with pytest.raises(anthropic.RateLimitError):
        client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=[{"role": "user", "content": "fail"}])
    (s,) = captured
    assert s["status"] == "error" and s["error_type"] == "rate_limit_error" and s["http_status"] == 429


def test_trace_grouping(captured):
    client = make_client()
    with llmobs.trace("pipeline", user_id="u1"):
        with llmobs.span("retrieve") as sp:
            sp["output"] = "3 docs"
            client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=MSGS)
        client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=MSGS)
    llm_inner, step, llm_outer = captured
    assert len({s["trace_id"] for s in captured}) == 1
    assert llm_inner["parent_id"] == step["id"] and llm_outer["parent_id"] is None
    assert all(s["trace_name"] == "pipeline" and s["user_id"] == "u1" for s in captured)


def test_async(captured):
    client = make_async_client()

    async def run():
        await client.messages.create(model="claude-opus-5-5", max_tokens=100, messages=MSGS)
        async with client.messages.stream(model="claude-opus-5-5", max_tokens=100, messages=MSGS) as stream:
            return "".join([t async for t in stream.text_stream])

    assert asyncio.run(run()) == "Paris."
    plain, streamed = captured
    assert plain["cost_usd"] == pytest.approx(EXPECTED_COST)
    assert streamed["streaming"] and streamed["ttft_ms"] is not None


def test_pricing_lookup():
    assert llmobs.compute_cost("anthropic.claude-sonnet-5-5", 1_000_000, 0) == pytest.approx(2.0)
    assert llmobs.compute_cost("claude-opus-5-5", 0, 1_000_000, speed="fast") == pytest.approx(40.0)
    assert llmobs.compute_cost("some-other-model", 10, 10) is None
