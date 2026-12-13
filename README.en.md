# bot-api-daily

[ภาษาไทย](README.md) · **English**

[![CI](https://github.com/amon1911/bot-api-daily/actions/workflows/ci.yml/badge.svg)](https://github.com/amon1911/bot-api-daily/actions/workflows/ci.yml)

A small daily ETL job: fetch the **Bank of Thailand USD/THB reference rate**
(weighted-average interbank rate, THB per 1 USD) and append the latest
**20 data points** to a local SQLite database.

```
BOT API ──Extract──► (period, rate) pairs ──Transform──► 20 validated rows ──Load──► SQLite
```

- **Idempotent:** run it as often as you like; a date is never stored twice.
- **Self-healing:** every run re-checks the last 45 calendar days, so missed days are filled in.
  The API accepts at most 31 days per request, so this takes two requests.
- **Safe with bad data:** an unbelievable or broken value fails the whole run; nothing partial is saved.
- **Auditable:** every run, successful or failed, is recorded in `ingestion_log`.

## Quick start

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 for you if needed.

```bash
uv sync                      # 1. install
cp .env.example .env         # 2. then put your API key in .env  (PowerShell: Copy-Item .env.example .env)
uv run bot-api-daily         # 3. run
```

Real output (first run, then a re-run that correctly adds nothing):

```
OK: 30 fetched, 20 kept, 20 new rows saved (newest: 2026-12-11)
OK: 30 fetched, 20 kept, 0 new rows saved (newest: 2026-12-11)
```

### Getting an API key

1. Sign up at <https://portal.api.bot.or.th>.
2. Subscribe to the **Exchange Rates** product ("Access with this plan"), then create an app
   from the cart and submit the request.
3. Once approved, copy the **Token** (not the Token Hash) from Profile → My apps.
4. Put it in `.env` as `BOT_API_KEY=...`. `.env` is git-ignored: never commit it.

The token never expires. If it leaks, use **Rotate credentials** on the portal.
`HTTP 403: Access to this API has been disallowed` means the token is wrong or not approved yet.

## Configuration

| Variable      | Required | Default                                   | Meaning                       |
|---------------|----------|-------------------------------------------|-------------------------------|
| `BOT_API_KEY` | yes      |                                           | Your BOT API key              |
| `BOT_DB_PATH` | no       | `.venv/bot_api_daily_AmonsakSukchaem.db`  | Where to write the SQLite DB  |

Values come from the environment; a local `.env` is loaded too. Real environment
variables win over `.env`, so a scheduler or CI can inject the key without a file.

> **Heads-up:** by default the DB lives in `.venv/`, as the assignment requires.
> Deleting or recreating `.venv` deletes the data. Set `BOT_DB_PATH` to keep it elsewhere.

## What gets stored

```mermaid
erDiagram
  ingestion_log ||..o{ usd_thb_daily : "inserted by (run_at = fetched_at)"
  ingestion_log {
    INTEGER run_id PK "AUTOINCREMENT"
    TEXT run_at "NOT NULL, UTC"
    TEXT window_start "Bangkok date"
    TEXT window_end "Bangkok date"
    INTEGER rows_fetched
    INTEGER rows_inserted
    TEXT status "success | failed"
    TEXT error "null on success"
  }
  usd_thb_daily {
    TEXT period PK "YYYY-MM-DD, Bangkok business day"
    REAL thb_per_usd "NOT NULL, > 0, THB per 1 USD"
    TEXT fetched_at "NOT NULL, UTC"
  }
```

- `usd_thb_daily` holds one row per business day. `period` is the primary key, so a date can never
  be stored twice.
- `ingestion_log` holds one row per run, successful or failed.
- The dotted line is a **logical** link, not a foreign key. A run stamps the same UTC timestamp on
  `fetched_at` and `run_at`, so you can see which run inserted which rows. One run inserts zero or
  more rows (zero on a re-run or a failed run). Each row was inserted by exactly one run.

Open the file with any SQLite tool (e.g. DB Browser for SQLite or the `sqlite3` CLI):

```sql
SELECT period, thb_per_usd FROM usd_thb_daily ORDER BY period DESC LIMIT 20;
SELECT run_at, status, rows_inserted, error FROM ingestion_log ORDER BY run_id DESC LIMIT 5;

-- Which run inserted each row
SELECT d.period, d.thb_per_usd, l.run_id
FROM usd_thb_daily d JOIN ingestion_log l ON l.run_at = d.fetched_at
ORDER BY d.period DESC;
```

## Asking questions about the data

`bot-api-report` summarizes what is stored as JSON. It opens the database read-only, so it
can never change the data:

```bash
uv run bot-api-report               # latest rate, day and 20-day move, low/high, freshness
uv run bot-api-report --spot 4000   # plus the effect on the Thai gold price at that spot
```

```json
"window_change": { "from": "2026-11-12", "to": "2026-12-11", "thb": 0.238, "pct": 0.7, "baht": "weakened" },
"gold": { "thb_change_per_0_10_fx_move": 189, "thb_change_from_window_fx_move": 450 }
```

The spot price of 4000 is a hypothetical input. Gold figures are estimates from
`spot × USD/THB × 0.473`, before dealer premium and spread.

In Claude Code, the project skill [`usd-thb-insights`](.claude/skills/usd-thb-insights/SKILL.md)
answers plain questions, for example "did the baht weaken this month, and what does that mean
for gold at 4,000 USD?". It runs this report, checks the data is fresh, and quotes the report's
numbers instead of doing the arithmetic itself.

## Exit codes

| Code | Meaning                                                    |
|------|------------------------------------------------------------|
| 0    | Success                                                    |
| 1    | The run failed (API, data or DB); recorded in `ingestion_log`, unless the DB itself is unusable (e.g. locked), then the reason goes to stderr only |
| 2    | Configuration problem, e.g. no API key; nothing ran        |

Logs go to stderr, the one-line result to stdout.

## Running it every day

Schedule `uv run bot-api-daily` once a day (cron, Windows Task Scheduler) from the
project folder. The exact time is not critical: if today's rate is not published
yet, the next run picks it up.

## Development

```bash
uv run pytest            # tests (no network, no API key needed)
uv run ruff check .      # lint
uv run ruff format .     # format
```

CI runs lint, format check and tests on Ubuntu and Windows for every push and pull request.

```
src/bot_api_daily/
  config.py     settings and data decisions (20 points, 45-day window, 20-50 range)
  client.py     Extract: the only module that knows the BOT API
  transform.py  Transform: validation and latest-20 selection (pure functions)
  storage.py    Load: SQLite schema, idempotent insert, run log
  models.py     DailyRate, shared by Transform and Load
  cli.py        wiring, exit codes
  report.py     read-only summary of the stored data (bot-api-report)
tests/          one test file per module
```

## More

- [`NOTES.md`](NOTES.md): what the assignment is for, the ambiguous points and how they were decided
- [User guide (Thai), online](https://amon1911.github.io/bot-api-daily/user_guide.html), source in
  [`docs/user_guide.html`](docs/user_guide.html)
- [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md): instructions for AI coding agents working on this repo

Data source: [Bank of Thailand API Portal](https://portal.api.bot.or.th).
