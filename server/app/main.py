"""Collector + query API for the LLM Observability dashboard."""

from __future__ import annotations

import logging
import math
import time
from collections import defaultdict
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from pydantic import Field, field_validator

from . import budgets, db, evals

log = logging.getLogger("llmobs.server")

app = FastAPI(title="LLM Observability")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
BUCKETS = {"1h": 300, "24h": 3600, "7d": 6 * 3600, "30d": 86400}
Range = Literal["1h", "24h", "7d", "30d"]


@app.on_event("startup")
def _startup() -> None:
    db.init()
    budgets.start_checker()


# ---------------------------------------------------------------- helpers

def pct(values: list[float], p: float) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    k = (len(vals) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def window(range_: str, end: float | None = None) -> tuple[float, float]:
    end = end or time.time()
    return end - RANGES[range_], end


def llm_rows(start: float, end: float, project: str | None) -> list[dict[str, Any]]:
    sql = (
        "SELECT id, model, started_at, latency_ms, ttft_ms, input_tokens, output_tokens, cache_read_tokens,"
        " cache_write_tokens, cost_usd, status, error_type, synthetic FROM spans"
        " WHERE kind = 'llm' AND started_at >= ? AND started_at < ?"
    )
    params: list[Any] = [start, end]
    if project:
        sql += " AND project = ?"
        params.append(project)
    return db.query(sql, params)


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    errors = sum(1 for r in rows if r["status"] == "error")
    inp = sum(r["input_tokens"] or 0 for r in rows)
    cache_read = sum(r["cache_read_tokens"] or 0 for r in rows)
    cache_write = sum(r["cache_write_tokens"] or 0 for r in rows)
    total_in = inp + cache_read + cache_write
    ok = [r for r in rows if r["status"] != "error"]
    return {
        "requests": n,
        "errors": errors,
        "error_rate": errors / n if n else None,
        "cost_usd": sum(r["cost_usd"] or 0 for r in rows),
        "input_tokens": inp,
        "output_tokens": sum(r["output_tokens"] or 0 for r in rows),
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "cache_hit_rate": cache_read / total_in if total_in else None,
        "latency_p50": pct([r["latency_ms"] for r in ok], 0.5),
        "latency_p95": pct([r["latency_ms"] for r in ok], 0.95),
        "ttft_p50": pct([r["ttft_ms"] for r in ok if r["ttft_ms"] is not None], 0.5),
        "ttft_p95": pct([r["ttft_ms"] for r in ok if r["ttft_ms"] is not None], 0.95),
    }


def avg_eval(start: float, end: float, project: str | None) -> float | None:
    sql = "SELECT AVG(e.score) AS s FROM evals e JOIN spans s ON s.id = e.span_id WHERE s.started_at >= ? AND s.started_at < ?"
    params: list[Any] = [start, end]
    if project:
        sql += " AND s.project = ?"
        params.append(project)
    return db.query(sql, params)[0]["s"]


# ---------------------------------------------------------------- ingest

class IngestBody(BaseModel):
    spans: list[dict[str, Any]]


@app.post("/api/ingest")
def ingest(body: IngestBody) -> dict[str, int]:
    valid = [s for s in body.spans if s.get("id") and s.get("trace_id")]
    return {"accepted": db.insert_spans(valid)}


# ---------------------------------------------------------------- metrics

@app.get("/api/projects")
def projects() -> list[str]:
    return [r["project"] for r in db.query("SELECT DISTINCT project FROM spans ORDER BY project")]


@app.get("/api/summary")
def summary(range_: Range = Query("24h", alias="range"), project: str | None = None) -> dict[str, Any]:
    start, end = window(range_)
    prev_start = start - RANGES[range_]
    cur_rows = llm_rows(start, end, project)
    cur = aggregate(cur_rows)
    prev = aggregate(llm_rows(prev_start, start, project))
    cur["eval_avg"] = avg_eval(start, end, project)
    prev["eval_avg"] = avg_eval(prev_start, start, project)
    return {
        "range": range_,
        "current": cur,
        "previous": prev,
        "synthetic_count": sum(r["synthetic"] for r in cur_rows),
    }


@app.get("/api/timeseries")
def timeseries(range_: Range = Query("24h", alias="range"), project: str | None = None) -> dict[str, Any]:
    start, end = window(range_)
    step = BUCKETS[range_]
    rows = llm_rows(start, end, project)
    first = math.floor(start / step) * step
    buckets: dict[float, list[dict[str, Any]]] = {first + i * step: [] for i in range(int((end - first) // step) + 1)}
    for r in rows:
        buckets.setdefault(math.floor(r["started_at"] / step) * step, []).append(r)

    models = sorted({r["model"] or "unknown" for r in rows})
    points = []
    for ts in sorted(buckets):
        b = buckets[ts]
        cost_by_model: dict[str, float] = defaultdict(float)
        for r in b:
            cost_by_model[r["model"] or "unknown"] += r["cost_usd"] or 0
        agg = aggregate(b)
        points.append({
            "ts": ts,
            "requests": agg["requests"],
            "errors": agg["errors"],
            "error_rate": agg["error_rate"],
            "cost_usd": agg["cost_usd"],
            "cost_by_model": dict(cost_by_model),
            "input_tokens": agg["input_tokens"],
            "output_tokens": agg["output_tokens"],
            "latency_p50": agg["latency_p50"],
            "latency_p95": agg["latency_p95"],
            "ttft_p50": agg["ttft_p50"],
        })
    return {"step": step, "models": models, "points": points}


@app.get("/api/models")
def models(range_: Range = Query("24h", alias="range"), project: str | None = None) -> list[dict[str, Any]]:
    start, end = window(range_)
    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in llm_rows(start, end, project):
        by_model[r["model"] or "unknown"].append(r)
    out = [{"model": m, **aggregate(rs)} for m, rs in by_model.items()]
    return sorted(out, key=lambda x: x["cost_usd"], reverse=True)


@app.get("/api/errors")
def errors(range_: Range = Query("24h", alias="range"), project: str | None = None) -> list[dict[str, Any]]:
    start, end = window(range_)
    sql = (
        "SELECT error_type, COUNT(*) AS count, MAX(started_at) AS last_seen, MAX(error_message) AS sample"
        " FROM spans WHERE kind = 'llm' AND status = 'error' AND started_at >= ? AND started_at < ?"
    )
    params: list[Any] = [start, end]
    if project:
        sql += " AND project = ?"
        params.append(project)
    return db.query(sql + " GROUP BY error_type ORDER BY count DESC", params)


# ---------------------------------------------------------------- traces

@app.get("/api/traces")
def list_traces(
    range_: Range = Query("24h", alias="range"),
    project: str | None = None,
    status: Literal["ok", "error", "refusal"] | None = None,
    model: str | None = None,
    q: str | None = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
) -> dict[str, Any]:
    start, end = window(range_)
    where = ["t.started_at >= ?", "t.started_at < ?"]
    params: list[Any] = [start, end]
    if project:
        where.append("t.project = ?")
        params.append(project)
    if model:
        where.append("EXISTS (SELECT 1 FROM spans m WHERE m.trace_id = t.id AND m.model = ?)")
        params.append(model)
    if q:
        where.append("(t.name LIKE ? OR t.user_id LIKE ? OR EXISTS (SELECT 1 FROM spans x WHERE x.trace_id = t.id AND x.output LIKE ?))")
        params += [f"%{q}%"] * 3
    having = ""
    if status:
        having = {
            "error": "HAVING SUM(s.status = 'error') > 0",
            "refusal": "HAVING SUM(s.status = 'refusal') > 0",
            "ok": "HAVING SUM(s.status != 'ok') = 0",
        }[status]
    base = f"""
        SELECT t.id, t.name, t.project, t.user_id, t.started_at, t.ended_at,
               COUNT(s.id) AS span_count,
               SUM(s.kind = 'llm') AS llm_calls,
               SUM(COALESCE(s.cost_usd, 0)) AS cost_usd,
               SUM(COALESCE(s.input_tokens, 0) + COALESCE(s.cache_read_tokens, 0) + COALESCE(s.cache_write_tokens, 0)) AS input_tokens,
               SUM(COALESCE(s.output_tokens, 0)) AS output_tokens,
               SUM(s.status = 'error') AS errors,
               SUM(s.status = 'refusal') AS refusals,
               GROUP_CONCAT(DISTINCT s.model) AS models,
               (SELECT AVG(e.score) FROM evals e JOIN spans es ON es.id = e.span_id WHERE es.trace_id = t.id) AS eval_avg
        FROM traces t JOIN spans s ON s.trace_id = t.id
        WHERE {' AND '.join(where)}
        GROUP BY t.id {having}
    """
    total = db.query(f"SELECT COUNT(*) AS n FROM ({base})", params)[0]["n"]
    rows = db.query(base + " ORDER BY t.started_at DESC LIMIT ? OFFSET ?", params + [limit, offset])
    for r in rows:
        r["duration_ms"] = ((r["ended_at"] or r["started_at"]) - r["started_at"]) * 1000
        r["models"] = [m for m in (r["models"] or "").split(",") if m]
        r["status"] = "error" if r["errors"] else "refusal" if r["refusals"] else "ok"
    return {"total": total, "items": rows}


@app.get("/api/traces/{trace_id}")
def get_trace(trace_id: str) -> dict[str, Any]:
    t = db.query("SELECT * FROM traces WHERE id = ?", (trace_id,))
    if not t:
        raise HTTPException(404, "trace not found")
    trace = t[0]
    trace["tags"] = db.unj(trace["tags"])
    trace["metadata"] = db.unj(trace["metadata"])
    spans = [db.decode_span(s) for s in db.query("SELECT * FROM spans WHERE trace_id = ? ORDER BY started_at", (trace_id,))]
    ids = [s["id"] for s in spans]
    marks = ",".join("?" * len(ids))
    ev = db.query(f"SELECT * FROM evals WHERE span_id IN ({marks}) ORDER BY id", ids) if ids else []
    fb = db.query(f"SELECT * FROM feedback WHERE span_id IN ({marks}) ORDER BY id", ids) if ids else []
    for s in spans:
        s["evals"] = [e for e in ev if e["span_id"] == s["id"]]
        s["feedback"] = [f for f in fb if f["span_id"] == s["id"]]
    return {"trace": trace, "spans": spans}


# ---------------------------------------------------------------- evals & feedback

@app.post("/api/spans/{span_id}/eval")
def eval_span(span_id: str) -> dict[str, Any]:
    try:
        return evals.evaluate_span(span_id)
    except evals.EvalError as e:
        raise HTTPException(400, str(e)) from e


class RunEvalsBody(BaseModel):
    limit: int = 20
    project: str | None = None


def _run_batch(span_ids: list[str]) -> None:
    for sid in span_ids:
        try:
            evals.evaluate_span(sid)
        except evals.EvalError as e:
            log.warning("eval %s failed: %s", sid, e)
            if "credentials" in str(e):
                return


@app.post("/api/evals/run")
def run_evals(body: RunEvalsBody, background: BackgroundTasks) -> dict[str, Any]:
    sql = (
        "SELECT s.id FROM spans s WHERE s.kind = 'llm' AND s.status = 'ok' AND s.output IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM evals e WHERE e.span_id = s.id)"
    )
    params: list[Any] = []
    if body.project:
        sql += " AND s.project = ?"
        params.append(body.project)
    ids = [r["id"] for r in db.query(sql + " ORDER BY s.started_at DESC LIMIT ?", params + [min(body.limit, 200)])]
    background.add_task(_run_batch, ids)
    return {"queued": len(ids), "judge_model": evals.JUDGE_MODEL}


class FeedbackBody(BaseModel):
    score: Literal[1, -1]
    comment: str | None = None


@app.post("/api/spans/{span_id}/feedback")
def feedback(span_id: str, body: FeedbackBody) -> dict[str, Any]:
    if not db.query("SELECT 1 FROM spans WHERE id = ?", (span_id,)):
        raise HTTPException(404, "span not found")
    with db.tx() as c:
        c.execute(
            "INSERT INTO feedback (span_id, score, comment, created_at) VALUES (?,?,?,?)",
            (span_id, body.score, body.comment, time.time()),
        )
    return {"ok": True}


@app.get("/api/evals/summary")
def evals_summary(range_: Range = Query("7d", alias="range"), project: str | None = None) -> dict[str, Any]:
    start, end = window(range_)
    pf, params = "", [start, end]
    if project:
        pf = " AND s.project = ?"
        params.append(project)
    rows = db.query(
        "SELECT e.span_id, e.criterion, e.score, e.created_at, e.judge_model, s.prompt_version, s.started_at, s.name,"
        " s.trace_id, s.model, s.synthetic FROM evals e JOIN spans s ON s.id = e.span_id"
        f" WHERE s.started_at >= ? AND s.started_at < ?{pf}",
        params,
    )
    by_criterion: dict[str, list[float]] = defaultdict(list)
    by_version: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    per_span: dict[str, dict[str, Any]] = {}
    for r in rows:
        by_criterion[r["criterion"]].append(r["score"])
        by_version[r["prompt_version"] or "unversioned"][r["criterion"]].append(r["score"])
        sp = per_span.setdefault(r["span_id"], {**{k: r[k] for k in ("span_id", "trace_id", "name", "model", "prompt_version", "started_at", "judge_model", "created_at", "synthetic")}, "scores": {}})
        sp["scores"][r["criterion"]] = r["score"]

    distribution = {str(i): 0 for i in range(1, 6)}
    daily: dict[float, list[float]] = defaultdict(list)
    for sp in per_span.values():
        overall = sum(sp["scores"].values()) / len(sp["scores"])
        sp["overall"] = overall
        distribution[str(min(5, max(1, round(overall))))] += 1
        daily[math.floor(sp["started_at"] / 86400) * 86400].append(overall)

    fb = db.query(
        f"SELECT f.score, COUNT(*) AS n FROM feedback f JOIN spans s ON s.id = f.span_id WHERE s.started_at >= ? AND s.started_at < ?{pf} GROUP BY f.score",
        params,
    )
    unevaluated = db.query(
        "SELECT COUNT(*) AS n FROM spans s WHERE s.kind = 'llm' AND s.status = 'ok' AND s.output IS NOT NULL"
        f" AND s.started_at >= ? AND s.started_at < ?{pf} AND NOT EXISTS (SELECT 1 FROM evals e WHERE e.span_id = s.id)",
        params,
    )[0]["n"]

    def mean(v: list[float]) -> float | None:
        return sum(v) / len(v) if v else None

    return {
        "criteria": list(evals.CRITERIA),
        "evaluated": len(per_span),
        "unevaluated": unevaluated,
        "judge_model": evals.JUDGE_MODEL,
        "by_criterion": {c: mean(by_criterion.get(c, [])) for c in evals.CRITERIA},
        "by_prompt_version": [
            {"prompt_version": v, "count": len(next(iter(cs.values()), [])), **{c: mean(cs.get(c, [])) for c in evals.CRITERIA}}
            for v, cs in sorted(by_version.items())
        ],
        "distribution": [{"score": k, "count": v} for k, v in distribution.items()],
        "daily": [{"ts": ts, "overall": mean(v), "count": len(v)} for ts, v in sorted(daily.items())],
        "feedback": {"up": next((r["n"] for r in fb if r["score"] == 1), 0), "down": next((r["n"] for r in fb if r["score"] == -1), 0)},
        "recent": sorted(per_span.values(), key=lambda s: s["started_at"], reverse=True)[:50],
        "synthetic_count": sum(1 for s in per_span.values() if s["synthetic"]),
    }


# ---------------------------------------------------------------- budgets & alerts

class BudgetBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    project: str | None = None
    period: Literal["daily", "monthly"] = "daily"
    limit_usd: float = Field(gt=0)
    thresholds: list[int] = [50, 80, 100]
    webhook_url: str | None = None
    enabled: bool = True

    @field_validator("thresholds")
    @classmethod
    def _thresholds(cls, v: list[int]) -> list[int]:
        v = sorted(set(v))
        if not v or any(t <= 0 or t > 1000 for t in v):
            raise ValueError("thresholds must be percentages between 1 and 1000")
        return v

    @field_validator("webhook_url")
    @classmethod
    def _webhook(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not v.startswith(("https://", "http://")):
            raise ValueError("webhook URL must start with https:// or http://")
        return v

    @field_validator("project")
    @classmethod
    def _project(cls, v: str | None) -> str | None:
        return (v or "").strip() or None


class BudgetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    project: str | None = None
    period: Literal["daily", "monthly"] | None = None
    limit_usd: float | None = Field(default=None, gt=0)
    thresholds: list[int] | None = None
    webhook_url: str | None = None  # "" clears it; omit to keep it
    enabled: bool | None = None


def _with_status(b: dict[str, Any]) -> dict[str, Any]:
    last = db.query("SELECT * FROM alerts WHERE budget_id = ? AND message IS NOT NULL ORDER BY fired_at DESC LIMIT 1", (b["id"],))
    return {**b, "status": budgets.status(b), "last_alert": last[0] if last else None}


@app.get("/api/budgets")
def list_budgets() -> list[dict[str, Any]]:
    return [_with_status(b) for b in budgets.list_budgets()]


@app.post("/api/budgets", status_code=201)
def create_budget(body: BudgetBody) -> dict[str, Any]:
    with db.tx() as c:
        cur = c.execute(
            "INSERT INTO budgets (name, project, period, limit_usd, thresholds, webhook_url, enabled, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (body.name, body.project, body.period, body.limit_usd, db.j(body.thresholds), body.webhook_url,
             int(body.enabled), time.time()),
        )
        budget_id = cur.lastrowid
    budgets.check_all()  # a budget created mid-period may already be over a threshold
    return _with_status(budgets.get_budget(budget_id))


@app.patch("/api/budgets/{budget_id}")
def update_budget(budget_id: int, patch: BudgetPatch) -> dict[str, Any]:
    current = budgets.get_budget(budget_id, mask=False)
    if not current:
        raise HTTPException(404, "budget not found")
    changes = patch.model_dump(exclude_unset=True)
    merged = BudgetBody(**{**{k: current[k] for k in BudgetBody.model_fields}, **changes})
    with db.tx() as c:
        c.execute(
            "UPDATE budgets SET name=?, project=?, period=?, limit_usd=?, thresholds=?, webhook_url=?, enabled=? WHERE id=?",
            (merged.name, merged.project, merged.period, merged.limit_usd, db.j(merged.thresholds), merged.webhook_url,
             int(merged.enabled), budget_id),
        )
    budgets.check_all()
    return _with_status(budgets.get_budget(budget_id))


@app.delete("/api/budgets/{budget_id}")
def delete_budget(budget_id: int) -> dict[str, bool]:
    with db.tx() as c:
        c.execute("DELETE FROM alerts WHERE budget_id = ?", (budget_id,))
        deleted = c.execute("DELETE FROM budgets WHERE id = ?", (budget_id,)).rowcount
    if not deleted:
        raise HTTPException(404, "budget not found")
    return {"ok": True}


@app.post("/api/budgets/{budget_id}/test")
def test_budget_webhook(budget_id: int) -> dict[str, Any]:
    b = budgets.get_budget(budget_id, mask=False)
    if not b:
        raise HTTPException(404, "budget not found")
    if not b["webhook_url"]:
        raise HTTPException(400, "this budget has no webhook URL")
    st = budgets.status(b)
    message = "🧪 Test alert from LLM Observability\n" + budgets.build_message(b, st, 0).split("\n", 1)[1]
    try:
        budgets.post_webhook(b["webhook_url"], message, {"test": True, "budget_id": b["id"], "budget": b["name"]})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"webhook call failed: {e}") from e
    return {"ok": True}


@app.post("/api/budgets/check")
def check_budgets_now() -> dict[str, Any]:
    return {"fired": budgets.check_all()}


@app.get("/api/alerts")
def list_alerts(limit: int = Query(100, le=500)) -> list[dict[str, Any]]:
    return db.query(
        "SELECT a.*, b.name AS budget_name, b.project, b.period FROM alerts a JOIN budgets b ON b.id = a.budget_id"
        " WHERE a.message IS NOT NULL ORDER BY a.fired_at DESC LIMIT ?",
        (limit,),
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
