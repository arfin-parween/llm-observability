"""Fill the database with 30 days of SYNTHETIC traffic so the dashboard has
something to show before real calls arrive. Every row is flagged synthetic and
the dashboard shows a banner while any is in view.

    python seed.py            # add demo data
    python seed.py --clear    # delete demo data only
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sdk"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import db  # noqa: E402
from llmobs.pricing import compute_cost  # noqa: E402

rng = random.Random(7)
DAY = 86400

SUPPORT_Q = [
    ("I was charged twice for my subscription this month.", "Sorry about the double charge. I've confirmed two payments on 3 March; the duplicate is refunded and will reach your card in 3-5 business days."),
    ("How do I reset my password?", "Go to Settings > Security and choose \"Reset password\". We'll email a link that is valid for 30 minutes."),
    ("Can I export my data to CSV?", "Yes. Open Reports, pick the date range, then Export > CSV. Exports over 100k rows arrive by email."),
    ("The mobile app crashes when I open the camera.", "Thanks for the report. Please update to version 4.12, which fixes a camera permission crash on Android 15."),
    ("Do you offer an education discount?", "We do: 50% off the Pro plan for verified students and teachers. Apply from the Billing page with your school email."),
]
RAG_Q = [
    ("What is our parental leave policy?", "Employees get 20 weeks of paid parental leave, usable within 12 months of the birth or adoption (Handbook section 4.2)."),
    ("Which regions does the EU data residency cover?", "EU residency stores data in Frankfurt and Dublin. Backups stay inside the EU (Data Processing Addendum, clause 7)."),
    ("Summarise the Q3 incident review.", "Q3 had two Sev-1 incidents, both from a misconfigured cache TTL. Actions: config validation in CI and a TTL alert."),
    ("What's the expense limit for client dinners?", "Up to $120 per person including tip, with pre-approval needed above $500 total (Expense Policy 2.3)."),
]
CODE_TASKS = [
    ("Fix the failing test in test_parser.py", "The tokenizer dropped trailing whitespace tokens. I changed `strip()` to `rstrip('\\n')` and the 14 parser tests pass."),
    ("Add pagination to the /users endpoint", "Added `limit`/`cursor` query params, an index on users.created_at, and tests for the first, middle and last page."),
    ("Upgrade the project to Python 3.12", "Bumped the version in pyproject, replaced the removed `distutils` import, and CI is green on 3.12."),
]

SUPPORT_SYSTEM = "You are the support assistant for Acme Cloud. Be concise, cite the account facts you used, and never promise refunds you cannot verify."
RAG_SYSTEM = "Answer using only the provided documents. Cite the section. If the documents do not contain the answer, say so."
CODE_SYSTEM = "You are a coding agent. Use the tools to read, edit and test the repository. Report what you changed."

ERRORS = [
    ("rate_limit_error", 429, "Number of request tokens has exceeded your per-minute rate limit", 0.012),
    ("overloaded_error", 529, "Overloaded", 0.005),
    ("APITimeoutError", None, "Request timed out.", 0.003),
    ("api_error", 500, "Internal server error", 0.002),
]


def jitter(mu: float, sigma: float = 0.35) -> float:
    return math.exp(math.log(mu) + rng.gauss(0, sigma))


class Builder:
    def __init__(self, trace_id: str, trace_name: str, project: str, t0: float, user: str):
        self.trace_id, self.trace_name, self.project, self.t, self.user = trace_id, trace_name, project, t0, user
        self.spans: list[dict] = []

    def _base(self, name: str, kind: str, parent: str | None) -> dict:
        return {
            "id": uuid.uuid4().hex, "trace_id": self.trace_id, "trace_name": self.trace_name, "parent_id": parent,
            "name": name, "kind": kind, "project": self.project, "user_id": self.user, "started_at": self.t,
            "metadata": {"synthetic": True}, "trace_metadata": {"synthetic": True}, "status": "ok",
        }

    def step(self, name: str, ms: float, parent: str | None = None, output: str | None = None) -> dict:
        s = self._base(name, "step", parent)
        s["latency_ms"] = ms
        s["output"] = output
        self.t += ms / 1000
        self.spans.append(s)
        return s

    def llm(self, name: str, model: str, system: str, user_msg: str, answer: str, *, out_tokens: int, in_tokens: int,
            cached: int = 0, streaming: bool = False, version: str | None = None, parent: str | None = None,
            ms_per_token: float = 12.0, tools: list[str] | None = None) -> dict:
        s = self._base(name, "llm", parent)
        roll = rng.random()
        acc = 0.0
        err = None
        for e in ERRORS:
            acc += e[3]
            if roll < acc:
                err = e
                break
        ttft = jitter(600 if "haiku" not in model else 250, 0.4)
        latency = ttft + out_tokens * jitter(ms_per_token, 0.2)
        s.update({
            "model": model, "streaming": streaming, "prompt_version": version,
            "request": {
                "params": {"model": model, "max_tokens": 16000},
                "system": system,
                "messages": [{"role": "user", "content": user_msg}],
                **({"tools": tools} if tools else {}),
            },
        })
        if err:
            s.update({
                "status": "error", "error_type": err[0], "http_status": err[1], "error_message": err[2],
                "latency_ms": jitter(400) if err[0] != "APITimeoutError" else 600_000,
                "input_tokens": 0, "output_tokens": 0, "cost_usd": 0,
            })
        else:
            cache_read = cached if rng.random() < 0.85 else 0
            cache_write = cached - cache_read
            refusal = rng.random() < 0.002
            s.update({
                "latency_ms": latency, "ttft_ms": ttft if streaming else None,
                "input_tokens": in_tokens, "output_tokens": out_tokens,
                "cache_read_tokens": cache_read, "cache_write_tokens": cache_write,
                "stop_reason": "refusal" if refusal else "end_turn",
                "status": "refusal" if refusal else "ok",
                "output": None if refusal else answer,
                "response": None if refusal else [{"type": "text", "text": answer}],
                "cost_usd": compute_cost(model, in_tokens, out_tokens, cache_read, cache_write),
            })
        self.t += s["latency_ms"] / 1000
        self.spans.append(s)
        return s


def support_trace(t0: float, version: str) -> list[dict]:
    q, a = rng.choice(SUPPORT_Q)
    b = Builder(uuid.uuid4().hex, "support-reply", "support-bot", t0, f"cust_{rng.randint(1000, 1400)}")
    root = b.step("handle-ticket", 0)
    b.llm("classify-ticket", "claude-haiku-5-5", "Classify the ticket: billing, account, bug, sales.", q, "billing",
          out_tokens=int(jitter(8)), in_tokens=int(jitter(220)), parent=root["id"], ms_per_token=4)
    b.step("fetch-account", jitter(90), parent=root["id"], output="plan=Pro, last_invoice=paid")
    b.llm("draft-reply", "claude-sonnet-5-5", SUPPORT_SYSTEM, q, a, out_tokens=int(jitter(180)),
          in_tokens=int(jitter(420)), cached=3200, streaming=True, version=version, parent=root["id"], ms_per_token=9)
    root["latency_ms"] = (b.t - t0) * 1000
    return b.spans


def rag_trace(t0: float, version: str) -> list[dict]:
    q, a = rng.choice(RAG_Q)
    b = Builder(uuid.uuid4().hex, "answer-question", "rag-search", t0, f"emp_{rng.randint(1, 300)}")
    root = b.step("rag-pipeline", 0)
    b.step("embed-query", jitter(40), parent=root["id"])
    b.step("vector-search", jitter(120), parent=root["id"], output="top_k=8, best_score=0.82")
    b.llm("answer", "claude-opus-5-5", RAG_SYSTEM, q, a, out_tokens=int(jitter(260)), in_tokens=int(jitter(6000, 0.5)),
          streaming=True, version=version, parent=root["id"], ms_per_token=14)
    root["latency_ms"] = (b.t - t0) * 1000
    return b.spans


def agent_trace(t0: float, version: str) -> list[dict]:
    task, result = rng.choice(CODE_TASKS)
    b = Builder(uuid.uuid4().hex, "coding-task", "code-agent", t0, f"dev_{rng.randint(1, 40)}")
    root = b.step("agent-run", 0)
    tools = ["read_file", "edit_file", "run_tests"]
    ctx = 4000
    for i in range(rng.randint(2, 5)):
        b.llm(f"agent-turn-{i + 1}", "claude-opus-5-5", CODE_SYSTEM, task, f"Calling {rng.choice(tools)}",
              out_tokens=int(jitter(350)), in_tokens=int(jitter(1500)), cached=ctx, parent=root["id"],
              version=version, tools=tools, ms_per_token=15)
        b.step(rng.choice(tools), jitter(800), parent=root["id"])
        ctx += 2500
    b.llm("final-report", "claude-opus-5-5", CODE_SYSTEM, task, result, out_tokens=int(jitter(220)),
          in_tokens=int(jitter(900)), cached=ctx, version=version, parent=root["id"], tools=tools)
    root["latency_ms"] = (b.t - t0) * 1000
    return b.spans


def synth_evals(spans: list[dict], now: float) -> tuple[list[tuple], list[tuple]]:
    evals, feedback = [], []
    for s in spans:
        if s["kind"] != "llm" or s["status"] != "ok" or not s.get("output") or s["name"].startswith(("agent-turn", "classify")):
            continue
        if rng.random() > 0.45:
            continue
        base = {"v1": 3.5, "v2": 4.1, "v3": 4.4}.get(s.get("prompt_version") or "", 3.8)
        for crit in ("relevance", "correctness", "helpfulness", "instruction_following"):
            score = min(5, max(1, round(rng.gauss(base + (0.3 if crit == "relevance" else 0), 0.8))))
            evals.append((s["id"], crit, score, "Synthetic score generated by seed.py.", "synthetic", min(now, s["started_at"] + 60)))
        if rng.random() < 0.15:
            feedback.append((s["id"], 1 if rng.random() < (base - 1) / 4 else -1, None, s["started_at"] + 120))
    return evals, feedback


def daily_weight(ts: float) -> float:
    hour = (ts % DAY) / 3600
    return 0.35 + 0.65 * math.exp(-((hour - 15) ** 2) / 18)  # busy mid-afternoon UTC


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clear", action="store_true", help="remove synthetic rows and exit")
    ap.add_argument("--days", type=int, default=30)
    args = ap.parse_args()
    db.init()
    with db.tx() as c:
        c.execute("DELETE FROM evals WHERE span_id IN (SELECT id FROM spans WHERE synthetic = 1)")
        c.execute("DELETE FROM feedback WHERE span_id IN (SELECT id FROM spans WHERE synthetic = 1)")
        c.execute("DELETE FROM traces WHERE id IN (SELECT trace_id FROM spans WHERE synthetic = 1)")
        c.execute("DELETE FROM spans WHERE synthetic = 1")
        c.execute("DELETE FROM alerts WHERE budget_id IN (SELECT id FROM budgets WHERE name LIKE 'Demo: %')")
        c.execute("DELETE FROM budgets WHERE name LIKE 'Demo: %'")
    if args.clear:
        print("Removed synthetic data and demo budgets.")
        return

    now = time.time()
    start = now - args.days * DAY
    all_spans: list[dict] = []
    t = start
    while t < now:
        t += rng.expovariate(1 / (240 / daily_weight(t)))  # ~1 trace / 4 min at peak
        if t >= now:
            break
        age = (now - t) / (args.days * DAY)
        version = "v1" if age > 0.6 else "v2" if age > 0.2 else "v3"
        kind = rng.random()
        maker = support_trace if kind < 0.55 else rag_trace if kind < 0.85 else agent_trace
        all_spans.extend(maker(t, version))

    all_spans = [s for s in all_spans if s["started_at"] < now]
    db.insert_spans(all_spans)
    evals, feedback = synth_evals(all_spans, now)
    with db.tx() as c:
        c.executemany("INSERT INTO evals (span_id, criterion, score, reasoning, judge_model, created_at) VALUES (?,?,?,?,?,?)", evals)
        c.executemany("INSERT INTO feedback (span_id, score, comment, created_at) VALUES (?,?,?,?)", feedback)
    with db.tx() as c:  # demo budgets, no webhook: alerts are only recorded in the dashboard
        c.executemany(
            "INSERT INTO budgets (name, project, period, limit_usd, thresholds, webhook_url, enabled, created_at)"
            " VALUES (?,?,?,?,?,NULL,1,?)",
            [
                ("Demo: support-bot daily", "support-bot", "daily", 0.40, "[50, 80, 100]", now),
                ("Demo: code-agent daily", "code-agent", "daily", 4.00, "[50, 80, 100]", now),
                ("Demo: all projects monthly", None, "monthly", 250.00, "[50, 80, 100]", now),
            ],
        )
    traces = len({s["trace_id"] for s in all_spans})
    print(f"Seeded {traces} synthetic traces, {len(all_spans)} spans, {len(evals) // 4} evaluated responses into {db.DB_PATH}")


if __name__ == "__main__":
    main()
