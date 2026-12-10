"""LLM-as-judge: Claude scores a recorded response on fixed criteria."""

from __future__ import annotations

import os
import time
from typing import Any

import anthropic
from pydantic import BaseModel, Field

from . import db

JUDGE_MODEL = os.environ.get("LLMOBS_JUDGE_MODEL", "claude-opus-5-5")
JUDGE_EFFORT = os.environ.get("LLMOBS_JUDGE_EFFORT", "medium")

CRITERIA = {
    "relevance": "Does the response address what the user actually asked?",
    "correctness": "Is the content factually and logically correct, with no invented facts?",
    "helpfulness": "Would the user be able to act on this response? Is it complete without padding?",
    "instruction_following": "Does it follow the system prompt and any format or style constraints given?",
}


class CriterionScore(BaseModel):
    score: int = Field(ge=1, le=5, description="1 = very poor, 5 = excellent")
    reasoning: str = Field(description="One or two sentences citing the specific part of the response that set the score")


class Verdict(BaseModel):
    relevance: CriterionScore
    correctness: CriterionScore
    helpfulness: CriterionScore
    instruction_following: CriterionScore


JUDGE_SYSTEM = """You evaluate responses produced by an AI assistant in production.

You receive the system prompt the assistant was given, the conversation, and the assistant's response.
Score the response from 1 to 5 on each criterion:

{criteria}

Scale: 5 excellent, 4 good with minor issues, 3 acceptable but clearly improvable, 2 poor, 1 fails the criterion.
Judge only the final response, using the conversation as context. A short response is not worse than a long one if it
fully answers. If you cannot verify a factual claim, do not penalise it unless it is implausible. Ground each
reasoning in a specific part of the response.""".format(
    criteria="\n".join(f"- {k}: {v}" for k, v in CRITERIA.items())
)

_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _render_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        if not isinstance(b, dict):
            parts.append(str(b))
        elif b.get("type") == "text":
            parts.append(b.get("text", ""))
        elif b.get("type") == "tool_use":
            parts.append(f"[tool call {b.get('name')}: {b.get('input')}]")
        elif b.get("type") == "tool_result":
            parts.append(f"[tool result: {_render_content(b.get('content'))}]")
        elif b.get("type") in ("image", "document"):
            parts.append(f"[{b['type']} omitted]")
    return "\n".join(p for p in parts if p)


def build_prompt(span: dict[str, Any]) -> str:
    req = span.get("request") or {}
    convo = "\n\n".join(
        f"[{m.get('role')}]\n{_render_content(m.get('content'))}" for m in (req.get("messages") or [])
    )
    response = span.get("output") or _render_content(span.get("response"))
    return (
        f"<system_prompt>\n{_render_content(req.get('system')) or '(none)'}\n</system_prompt>\n\n"
        f"<conversation>\n{convo or '(not captured)'}\n</conversation>\n\n"
        f"<response>\n{response}\n</response>"
    )


class EvalError(Exception):
    pass


def evaluate_span(span_id: str) -> dict[str, Any]:
    rows = db.query("SELECT * FROM spans WHERE id = ?", (span_id,))
    if not rows:
        raise EvalError("span not found")
    span = db.decode_span(rows[0])
    if span["kind"] != "llm":
        raise EvalError("only LLM spans can be evaluated")
    if not (span.get("output") or span.get("response")):
        raise EvalError("this span has no captured response to evaluate")

    try:
        result = client().messages.parse(
            model=JUDGE_MODEL,
            max_tokens=16000,
            system=JUDGE_SYSTEM,
            output_config={"effort": JUDGE_EFFORT},
            messages=[{"role": "user", "content": build_prompt(span)}],
            output_format=Verdict,
        )
    except anthropic.AuthenticationError as e:
        raise EvalError("Anthropic credentials missing or invalid: set ANTHROPIC_API_KEY for the server") from e
    except anthropic.RateLimitError as e:
        raise EvalError("judge model is rate limited, try again shortly") from e
    except anthropic.APIStatusError as e:
        raise EvalError(f"judge call failed ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise EvalError("could not reach the Anthropic API") from e

    if result.stop_reason == "refusal" or result.parsed_output is None:
        raise EvalError(f"judge returned no verdict (stop_reason={result.stop_reason})")

    verdict: Verdict = result.parsed_output
    now = time.time()
    with db.tx() as c:
        c.execute("DELETE FROM evals WHERE span_id = ?", (span_id,))
        for name in CRITERIA:
            cs: CriterionScore = getattr(verdict, name)
            c.execute(
                "INSERT INTO evals (span_id, criterion, score, reasoning, judge_model, created_at) VALUES (?,?,?,?,?,?)",
                (span_id, name, cs.score, cs.reasoning, result.model, now),
            )
    return {"span_id": span_id, "judge_model": result.model, "scores": verdict.model_dump()}
