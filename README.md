# LLM Observability Dashboard

See what your Claude-powered app is doing in production: what it costs, how fast it is, where it fails and how good its answers are.

![Overview: cost by model, requests, latency and error rate](docs/overview.png)

<table>
  <tr>
    <td width="50%"><img src="docs/trace-detail.png" alt="Trace detail: span waterfall of an agent run with the prompt, response and eval controls"></td>
    <td width="50%"><img src="docs/evals.png" alt="Evals: LLM-as-judge scores by prompt version and over time"></td>
  </tr>
  <tr>
    <td align="center"><b>Trace detail</b>: every LLM call and step in one request</td>
    <td align="center"><b>Evals</b>: judge scores by prompt version and over time</td>
  </tr>
</table>

<sub>Screenshots show the synthetic demo data from <code>server/seed.py</code>.</sub>

It has three parts:

| Part | What it does |
|---|---|
| `sdk/` (`llmobs`) | Wraps the Anthropic Python SDK. Every `messages.create` / `messages.stream` call is recorded with tokens (including cache reads and writes), cost, latency, time to first token, errors, prompt and response. Calls can be grouped into traces with nested steps. |
| `server/` | FastAPI collector that stores spans in SQLite and serves the metrics API. It also runs the LLM-as-judge evals with Claude and checks budgets every minute. |
| `web/` | Next.js dashboard with five pages: **Overview** (cost, volume, latency, errors, cache hit rate, eval score), **Traces** (search and filter), **Trace detail** (span waterfall, prompt and response, evals, feedback), **Evals** (scores by prompt version and over time) and **Budgets** (spend limits with Slack/Discord alerts). |

```
your app ──llmobs──▶ POST /api/ingest ──▶ SQLite ◀── FastAPI ◀── Next.js dashboard
                                                       │
                                                       └── Claude as judge (evals)
```

## Quick start

Requires Python 3.10+ and Node 20+.

```bash
# 1. Backend
python -m venv .venv
.venv/Scripts/activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r server/requirements.txt -e sdk

cd server
python seed.py                    # optional: 30 days of synthetic demo data
uvicorn app.main:app --port 8000 --reload

# 2. Dashboard (second terminal)
cd web
npm install
npm run dev                       # http://localhost:3000
```

Demo data is flagged as synthetic, and the dashboard shows a banner whenever it is in view. Remove it with `python seed.py --clear`.

Filters can go in the URL, so a view can be shared as a link: `http://localhost:3000/evals?range=30d&project=support-bot`.

## Instrument your app

```python
import anthropic, llmobs

client = llmobs.instrument(anthropic.Anthropic(), project="support-bot", prompt_version="v2")

# Use the client exactly as before; every call is recorded.
msg = client.messages.create(model="claude-opus-5-5", max_tokens=16000, messages=[...])

# Optional per-call tags (removed before the request is sent):
client.messages.create(..., llmobs_name="classify-ticket", llmobs_user_id="u_42",
                       llmobs_metadata={"tenant": "acme"})

# Group several calls and steps into one trace:
with llmobs.trace("answer-question", user_id="u_42"):
    with llmobs.span("vector-search") as step:
        docs = search(query)
        step["output"] = f"{len(docs)} docs"
    with client.messages.stream(model="claude-opus-5-5", max_tokens=64000, messages=[...]) as stream:
        for text in stream.text_stream:
            print(text, end="")
```

This works the same with `anthropic.AsyncAnthropic`. Spans are sent in batches on a background thread, so recording never blocks or breaks your requests. If the collector is down, spans are dropped with a warning.

To try it with real calls, run `python examples/demo.py`. It needs credentials: `ant auth login`, or set `ANTHROPIC_API_KEY`.

### Settings (environment variables or `llmobs.configure(...)`)

| Variable | Default | |
|---|---|---|
| `LLMOBS_ENDPOINT` | `http://localhost:8000` | Collector URL |
| `LLMOBS_PROJECT` | `default` | Project name when `instrument()` doesn't set one |
| `LLMOBS_CAPTURE_CONTENT` | `true` | Set `false` to keep metrics only and never store prompts or responses |
| `LLMOBS_MAX_FIELD_CHARS` | `20000` | Longer strings are truncated; base64 images are never stored |
| `LLMOBS_ENABLED` | `true` | Kill switch |

## Cost calculation

Prices live in [sdk/llmobs/pricing.py](sdk/llmobs/pricing.py), in USD per million tokens at Anthropic first-party list prices. Cache writes cost 1.25× the input price for the 5-minute TTL and 2× for the 1-hour TTL. Cache reads use the model's cache-read price. Fast mode doubles the price on the models that offer it. If your contract differs, edit the table or call `llmobs.set_price(...)`. Unknown models are recorded with no cost.

## Quality evals

On a trace's detail page, click **Run eval**, or click **Evaluate latest 20** on the Evals page. Claude then scores the response from 1 to 5 on relevance, correctness, helpfulness and instruction following, with a one-line reason for each score. The judge uses structured outputs (`messages.parse`), so it returns a validated verdict.

The server needs Anthropic credentials for this (`ANTHROPIC_API_KEY`, or an `ant auth login` profile). Each eval is a billed API call.

| Variable | Default |
|---|---|
| `LLMOBS_JUDGE_MODEL` | `claude-opus-5-5` |
| `LLMOBS_JUDGE_EFFORT` | `medium` |

To compare prompts, tag calls with `prompt_version`. The Evals page charts each version's scores side by side. Thumbs up/down on a span records user feedback next to the judge scores.

## Budget alerts

![Budgets: spend against limits, with thresholds and forecasts](docs/budgets.png)

On the **Budgets** page, create a spending limit for one project or for all of them, per UTC day or month. Each budget has alert thresholds (50%, 80% and 100% by default) and an optional webhook URL.

- The server checks every budget once a minute. The first time spend crosses a threshold in a period, it records an alert and posts to the webhook. Each threshold alerts **once per period**, even across server restarts. If spend jumps past several thresholds at once, you get one message for the highest.
- The webhook body has `text` (Slack) and `content` (Discord), so incoming webhooks from both work without changes. It also carries an `llmobs` object with the numbers, for any other endpoint.
- Each budget shows spend so far, percent used and a straight-line forecast for the end of the period. A budget whose forecast exceeds its limit is marked **Forecast over limit** before any threshold fires.
- Budgets that need attention also appear in a strip at the top of the Overview page.
- **Send test** posts a sample message so you can check the webhook. The full webhook URL is never returned by the API.

| Variable | Default | |
|---|---|---|
| `LLMOBS_ALERT_INTERVAL` | `60` | Seconds between checks; `0` turns the checker off |
| `LLMOBS_DASHBOARD_URL` | `http://localhost:3000` | Link included in alert messages |

A Slack alert looks like this:

> ⚠️ Budget *Support bot daily* reached 80% of its limit
> Spend today (UTC): $41.20 of $50.00 (82%) for project `support-bot`.
> Forecast for the full period: $63.10.
> Dashboard: http://localhost:3000/budgets

`seed.py` adds three demo budgets (names start with `Demo:`, no webhook), and `seed.py --clear` removes them.

## API

| Method | Path | |
|---|---|---|
| POST | `/api/ingest` | `{"spans": [...]}` from the SDK |
| GET | `/api/summary?range=24h&project=` | Totals and the same totals for the previous period |
| GET | `/api/timeseries` | Bucketed cost by model, requests, errors and latency percentiles |
| GET | `/api/models`, `/api/errors` | Breakdowns by model and by error type |
| GET | `/api/traces`, `/api/traces/{id}` | Trace list with filters, and a full trace with its spans, evals and feedback |
| POST | `/api/spans/{id}/eval` | Run the judge on one response |
| POST | `/api/evals/run` | Queue the judge for the latest N unevaluated responses |
| POST | `/api/spans/{id}/feedback` | `{"score": 1 \| -1, "comment": "..."}` |
| GET | `/api/evals/summary` | Scores by criterion, by prompt version and by day |
| GET / POST | `/api/budgets` | List budgets with current spend and forecast, or create one |
| PATCH / DELETE | `/api/budgets/{id}` | Update (send `"webhook_url": ""` to remove the webhook) or delete |
| POST | `/api/budgets/{id}/test` | Send a test message to the budget's webhook |
| POST | `/api/budgets/check` | Run the budget check now instead of waiting for the next minute |
| GET | `/api/alerts` | Alert history with delivery status |

`range` is one of `1h`, `24h`, `7d` or `30d`.

## Tests

```bash
python -m pytest sdk/tests server/tests
```

The tests run offline.

- **SDK tests:** a mocked HTTP transport stands in for the Claude API. They cover plain calls, both streaming styles, async, error capture, trace nesting and pricing.
- **Budget tests:** these use a temporary database and a local HTTP server in place of Slack. They check that thresholds fire once per period, that project and period scoping work, that failed deliveries are recorded, and that validation and test messages behave correctly.

## Ideas for next steps

- Swap SQLite for Postgres or ClickHouse once you pass a few million spans.
- Export to OpenTelemetry so traces also reach an existing Grafana or Jaeger setup.
- Instrument `client.beta.messages` and the tool runner.
- Add a reference-answer eval mode for golden datasets.
