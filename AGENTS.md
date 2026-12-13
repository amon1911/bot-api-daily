# AGENTS.md

Single source of truth for every AI coding agent working on this repo.
Claude Code loads it through `CLAUDE.md`; Windsurf through `.windsurf/rules/`.
Keep it short: every line here is read on every task.

## What this project is

A daily ETL job: fetch the Bank of Thailand (BOT) USD/THB reference rate
(weighted-average interbank rate, **THB per 1 USD**) and append it to SQLite.

Why it matters: USD/THB is one of the two drivers of the Thai gold price
(`price per baht-weight ≈ spot USD/oz × USD/THB × 0.473`), so this feed supports
pricing, valuation and reporting downstream.

## Commands

| Task             | Command                                        |
|------------------|------------------------------------------------|
| Install / sync   | `uv sync`                                      |
| Run the pipeline | `uv run bot-api-daily`                         |
| Summarize data   | `uv run bot-api-report [--spot USD_PER_OZ]` (read-only JSON) |
| Test             | `uv run pytest`                                |
| Lint / format    | `uv run ruff check .` / `uv run ruff format .` |

Use `uv` for everything. Never `pip install`. Add dependencies with `uv add`.

## Architecture: Extract → Transform → Load

```
src/bot_api_daily/
  config.py     settings from env vars, file paths. No network, no disk writes.
  models.py     DailyRate: the data shape passed from Transform to Load.
  client.py     Extract: HTTP call to the BOT API (timeout, retry). Returns raw (period, rate)
                pairs. The only module that knows the API's URL, auth and JSON shape.
  transform.py  Transform: validate values, keep the latest N points. Knows nothing about
                the API. Pure functions, no I/O (not even the clock).
  storage.py    Load: SQLite schema, idempotent insert, run log.
  cli.py        Wires the steps together. The only place that decides exit codes
                (0 success, 1 run failed and logged, 2 configuration problem).
  report.py     Not part of the ETL: read-only summary of the stored data (bot-api-report),
                for people and for the `usd-thb-insights` skill. Opens the DB read-only.
```

One responsibility per module. `transform.py` stays pure so it is testable
without network or disk. Steps share data only through `models.py`, never by
importing each other.

## Data contract

**Source:** `GET https://gateway.api.bot.or.th/Stat-ReferenceRate/v2/DAILY_REF_RATE/`

Verified against real responses on 2026-12-13 (saved in `tests/fixtures/`):

- Auth: header `Authorization: <token>`, raw token, no `Bearer`. Bad token -> **403** `{"error": ...}`.
- Params: `start_period`, `end_period` (YYYY-MM-DD). **Max 31 days per request**, else
  400 `{"moreInformation": [{"message": "Exceed limit period. Limit period is 31 days"}]}`.
- Response: `result.data.data_detail` is a **list** of `{"period", "rate"}` strings, newest
  first, business days only (weekends and holidays are absent); rates have 7 decimals.
- A range with no business day returns one placeholder row `{"period": "", "rate": ""}`.
- The published OpenAPI spec calls `data_detail` an object; reality is a list. Trust fixtures.
- `x-ratelimit-*` headers are meaningless (-1/0/0). Plan limit: 200 calls per hour.

Anything not listed here is unknown: do not guess. Ask the human, then update this section.

**Destination:** SQLite at `.venv/bot_api_daily_<Name>.db` (override with env `BOT_DB_PATH`).

```sql
usd_thb_daily (
  period       TEXT PRIMARY KEY,                     -- 'YYYY-MM-DD'
  thb_per_usd  REAL NOT NULL CHECK (thb_per_usd > 0),
  fetched_at   TEXT NOT NULL                         -- UTC ISO-8601
)
ingestion_log (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,  run_at TEXT NOT NULL,
  window_start TEXT, window_end TEXT,
  rows_fetched INTEGER, rows_inserted INTEGER,
  status TEXT NOT NULL CHECK (status IN ('success', 'failed')),
  error TEXT
)
```

## Decisions

Do not change these without asking. Record any change in `NOTES.md`.

| # | Topic | Decision | Why |
|---|-------|----------|-----|
| 1 | "20 days" vs "20 data points" | Keep the latest **20 data points**; query 45 calendar days back | No data on weekends and Thai holidays |
| 1b | API limit of 31 days per request | Split the 45-day window into back-to-back chunks of ≤ 31 days (2 requests) | Real data: one 31-day request gave only 19 points (2 December holidays) |
| 2 | Re-runs | Insert only new `period`s with `ON CONFLICT(period) DO NOTHING`; a re-run changes nothing. Never `INSERT OR IGNORE`: it also silently drops rows that break CHECK / NOT NULL | Brief says "append"; the job must be idempotent without hiding bad data |
| 3 | Revised values | Never overwrite; log a warning if a stored date's rate differs | Append-only, but revisions stay visible |
| 4 | DB location | `.venv/` by default (brief), overridable by env | `.venv` is disposable; risk documented in `NOTES.md` |
| 5 | Timezone | "Today" means `Asia/Bangkok` | The machine or CI may run in UTC |
| 6 | Today's rate not yet published | Not an error; the next run backfills it | The lookback window self-heals gaps |
| 7 | Data quality | Parse with `Decimal`; reject rates outside 20–50; all-or-nothing per run | Bad data must never reach the DB |

## Coding rules

- Python 3.12, type hints, small functions, standard library first.
- No new dependency without asking.
- Use `logging`, not `print`. The only exceptions are program output on stdout: the pipeline's
  one-line summary and the report's JSON.
- Readable over clever: a human must be able to explain every line in an interview.
- Comments explain *why*, not *what*.

## Known pitfalls

Mistakes already made in this repo, by an AI agent or by the spec. Do not repeat them.

- `ZoneInfo("Asia/Bangkok")` fails on Windows without the `tzdata` package. CI runs Windows to catch it.
- `date.fromisoformat` also accepts `20261201`. Parse API dates with `strptime("%Y-%m-%d")`.
- `Decimal(0.1)` keeps float noise: use `Decimal(str(value))`. `Decimal("NaN")` parses: check `is_finite()`.
- `INSERT OR IGNORE` hides CHECK / NOT NULL violations (decision 2).
- `with sqlite3.connect(...)` commits but never closes the connection. Close it yourself.
- An empty API answer looks like success. Treat it as a failed run.
- Windows PowerShell 5.1 breaks `git commit -m` when the message has double quotes. Use `git commit -F <file>`.

## Guardrails

- Never read, print, log or commit `.env` or any API key.
- Tests never call the real API: use `httpx.MockTransport` with fixtures.
- Never commit `*.db`. Never edit `uv.lock` by hand.
- One writer at a time: if a file changed outside your session, re-read it before editing.
- Do not commit or push unless the human asks.

## Definition of done

1. `uv run ruff check .` passes
2. `uv run pytest` passes
3. README / AGENTS.md updated if behaviour or commands changed
4. Report back: what changed, why, and anything still unverified
