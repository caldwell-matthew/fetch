<img src="./fetch_logo.svg" alt="Fetch" height="200"/>

# Fetch! 

Tools for getting things in and out of Datadog.

| Path | What |
|---|---|
| `fetch.py` | "Fetch" Synthetics browser tests as JSON, and "throw" them back. See [DOCS.md](DOCS.md) |
| `backup_all.py` | Save every Synthetics test to a dated folder (read-only) |
| `replay.py` | Replay a fetched browser test in local Chromium, without a billed Datadog run |
| `rum/` | Pull a week of RUM errors into a DataFrame, or into SQL Server from a weekly AWS Lambda |
| `e2e/` | Playwright helpers that keep Datadog's step rules, for moving tests off Datadog |

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # then fill it in
```

Every key, host and login is read from `.env` or the environment. Datadog keys:
[API](https://app.datadoghq.com/organization-settings/api-keys) ·
[Application](https://app.datadoghq.com/organization-settings/application-keys).

## Synthetics

```bash
.venv/bin/python backup_all.py          # do this first
.venv/bin/python fetch.py               # runs main(): edit it to call what you need
.venv/bin/playwright install chromium
.venv/bin/python replay.py "My Test"
```

`throw()`, `traversal_edit()`, `full_restore()`, `delete()` and `nuke()` change your Datadog account. Read
[DOCS.md](DOCS.md) first.

## RUM errors

```bash
.venv/bin/pip install -r rum/requirements.txt
.venv/bin/python rum/rum.py             # prints last week's errors by type
```

To load them weekly, create the table with `rum/schema.sql`, build `rum/Dockerfile` as a Lambda image, set the
`DD_*` and `SQL_*` variables on the function, and schedule it for Sundays. Raise the function's timeout (15 minutes
is the maximum) and memory (1024 MB is a fair start): AWS's defaults, 3 seconds and 128 MB, are too small. Each run
loads the last full week, Sunday to Saturday UTC, and skips events already in the table, so a repeated run is safe.
The rows include user names, ids and cities: treat the table as personal data.

## Playwright

```bash
cd e2e && npm install && npx playwright install chromium
npx playwright test                     # needs BASE_URL
```

## Tests

```bash
.venv/bin/python -m pytest              # offline; rum tests need rum/requirements.txt
```

## Created By

Matthew Caldwell
