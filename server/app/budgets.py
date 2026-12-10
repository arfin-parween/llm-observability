"""Budget alerts: spend limits per project and period, checked in the background.

Each budget has thresholds (percent of the limit). The first time spend in the
current period crosses a threshold, one alert is recorded and posted to the
budget's webhook. The UNIQUE(budget_id, period_start, threshold) constraint
guarantees an alert fires once per threshold per period, even across restarts.

Webhook payload works with Slack and Discord incoming webhooks as-is
(`text` / `content`) and carries the structured fields for anything else.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from . import db

log = logging.getLogger("llmobs.budgets")

CHECK_INTERVAL = float(os.environ.get("LLMOBS_ALERT_INTERVAL", "60"))  # seconds; 0 disables the loop
PUBLIC_URL = os.environ.get("LLMOBS_DASHBOARD_URL", "http://localhost:3000")


# ---------------------------------------------------------------- periods

def period_bounds(period: str, now: float | None = None) -> tuple[float, float]:
    """Current period [start, end) in UTC epoch seconds."""
    now = now if now is not None else time.time()
    if period == "daily":
        start = now - now % 86400
        return start, start + 86400
    if period == "monthly":
        d = datetime.fromtimestamp(now, tz=timezone.utc)
        start = datetime(d.year, d.month, 1, tzinfo=timezone.utc)
        end = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=timezone.utc)
        return start.timestamp(), end.timestamp()
    raise ValueError(f"unknown period: {period}")


def spend(project: str | None, start: float, end: float) -> float:
    sql = "SELECT COALESCE(SUM(cost_usd), 0) AS s FROM spans WHERE started_at >= ? AND started_at < ?"
    params: list[Any] = [start, end]
    if project:
        sql += " AND project = ?"
        params.append(project)
    return db.query(sql, params)[0]["s"]


def status(budget: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """Spend, percentage used and end-of-period forecast for a budget."""
    now = now if now is not None else time.time()
    start, end = period_bounds(budget["period"], now)
    # Bound by the period end, not `now`: a span stamped in the same clock tick (Windows ticks
    # every ~16 ms) or by an app server whose clock runs slightly ahead still counts.
    used = spend(budget["project"], start, end)
    elapsed = (now - start) / (end - start)
    # A forecast from the first few minutes of a period is noise; wait for 5% of it.
    forecast = used / elapsed if elapsed >= 0.05 else None
    pct = used / budget["limit_usd"] * 100 if budget["limit_usd"] else 0
    thresholds = budget["thresholds"]
    if pct >= 100:
        level = "over"
    elif any(pct >= t for t in thresholds):
        level = "warning"
    elif forecast is not None and forecast > budget["limit_usd"]:
        level = "trending_over"
    else:
        level = "ok"
    return {
        "period_start": start,
        "period_end": end,
        "spend_usd": used,
        "percent_used": pct,
        "forecast_usd": forecast,
        "level": level,
    }


# ---------------------------------------------------------------- storage

def _decode(row: dict[str, Any], mask: bool = True) -> dict[str, Any]:
    row["thresholds"] = json.loads(row["thresholds"])
    row["enabled"] = bool(row["enabled"])
    url = row.get("webhook_url")
    row["has_webhook"] = bool(url)
    if mask and url:
        # Webhook secrets live in the path (Slack, Discord), so only the host is ever returned.
        parts = urlsplit(url)
        row["webhook_url"] = f"{parts.scheme}://{parts.hostname}/…"
    return row


def list_budgets(mask: bool = True) -> list[dict[str, Any]]:
    return [_decode(r, mask) for r in db.query("SELECT * FROM budgets ORDER BY id")]


def get_budget(budget_id: int, mask: bool = True) -> dict[str, Any] | None:
    rows = db.query("SELECT * FROM budgets WHERE id = ?", (budget_id,))
    return _decode(rows[0], mask) if rows else None


# ---------------------------------------------------------------- delivery

def _fmt_usd(v: float) -> str:
    return f"${v:,.2f}"


def build_message(budget: dict[str, Any], st: dict[str, Any], threshold: int) -> str:
    scope = f"project `{budget['project']}`" if budget["project"] else "all projects"
    period = "today (UTC)" if budget["period"] == "daily" else "this month (UTC)"
    head = (
        f"🚨 Budget *{budget['name']}* is over its limit"
        if threshold >= 100
        else f"⚠️ Budget *{budget['name']}* reached {threshold}% of its limit"
    )
    lines = [
        head,
        f"Spend {period}: {_fmt_usd(st['spend_usd'])} of {_fmt_usd(budget['limit_usd'])} "
        f"({st['percent_used']:.0f}%) for {scope}.",
    ]
    if st["forecast_usd"] is not None:
        lines.append(f"Forecast for the full period: {_fmt_usd(st['forecast_usd'])}.")
    lines.append(f"Dashboard: {PUBLIC_URL}/budgets")
    return "\n".join(lines)


def post_webhook(url: str, message: str, data: dict[str, Any]) -> None:
    if not url.startswith(("https://", "http://")):
        raise ValueError("webhook URL must start with http:// or https://")
    body = json.dumps({"text": message, "content": message, "llmobs": data}, default=str).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


# ---------------------------------------------------------------- checking

def check_all(now: float | None = None) -> list[dict[str, Any]]:
    """Evaluate every enabled budget; fire alerts for newly crossed thresholds. Returns new alerts."""
    now = now if now is not None else time.time()
    fired = []
    for b in list_budgets(mask=False):
        if not b["enabled"]:
            continue
        st = status(b, now)
        crossed = [t for t in sorted(b["thresholds"]) if st["percent_used"] >= t]
        if not crossed:
            continue
        # Only the highest newly crossed threshold is announced; lower ones are recorded as covered.
        already = {
            r["threshold"]
            for r in db.query(
                "SELECT threshold FROM alerts WHERE budget_id = ? AND period_start = ?", (b["id"], st["period_start"])
            )
        }
        new = [t for t in crossed if t not in already]
        if not new:
            continue
        top = max(new)
        message = build_message(b, st, top)
        try:
            with db.tx() as c:
                for t in new:
                    c.execute(
                        "INSERT INTO alerts (budget_id, period_start, threshold, spend_usd, limit_usd, message, fired_at, delivery)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (b["id"], st["period_start"], t, st["spend_usd"], b["limit_usd"],
                         message if t == top else None, now, "pending" if t == top else "covered"),
                    )
        except sqlite3.IntegrityError:
            continue  # another checker got there first

        delivery, error = "no webhook", None
        if b["webhook_url"]:
            try:
                post_webhook(b["webhook_url"], message, {
                    "budget_id": b["id"], "budget": b["name"], "project": b["project"], "period": b["period"],
                    "threshold": top, "spend_usd": st["spend_usd"], "limit_usd": b["limit_usd"],
                    "forecast_usd": st["forecast_usd"], "period_start": st["period_start"],
                })
                delivery = "sent"
            except Exception as e:  # noqa: BLE001
                delivery, error = "failed", str(e)[:500]
                log.warning("budget %s: webhook failed: %s", b["id"], e)
        with db.tx() as c:
            c.execute(
                "UPDATE alerts SET delivery = ?, delivery_error = ? WHERE budget_id = ? AND period_start = ? AND threshold = ?",
                (delivery, error, b["id"], st["period_start"], top),
            )
        fired.append({"budget_id": b["id"], "threshold": top, "delivery": delivery, "message": message})
        log.info("budget alert: %s", message.splitlines()[0])
    return fired


_thread: threading.Thread | None = None


def start_checker() -> None:
    global _thread
    if CHECK_INTERVAL <= 0 or (_thread and _thread.is_alive()):
        return

    def loop() -> None:
        while True:
            try:
                check_all()
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("budget check failed")
            time.sleep(CHECK_INTERVAL)

    _thread = threading.Thread(target=loop, name="llmobs-budgets", daemon=True)
    _thread.start()
