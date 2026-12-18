import os
from datetime import datetime, timedelta, timezone
import certifi
import pandas as pd
from dotenv import load_dotenv
from datadog_api_client import ApiClient
from datadog_api_client.v1 import Configuration
from datadog_api_client.v1.api.authentication_api import AuthenticationApi
from datadog_api_client.v2.api.rum_api import RUMApi
from datadog_api_client.v2.model.rum_sort import RUMSort

load_dotenv()  # the repo-root .env; on Lambda, the function's own variables

configuration = Configuration(ssl_ca_cert=certifi.where())
configuration.api_key["apiKeyAuth"] = os.environ["DD_API_KEY"]
configuration.api_key["appKeyAuth"] = os.environ["DD_APP_KEY"]

REAL_ERRORS_QUERY = (
    "@type:error "
    "@error.source:source "
    "-@error.type:AbortError "
    "-@error.type:IgnoredEventCancel"
)

def _tag_prefix(tags: list | None, prefix: str) -> str:
    for t in tags or []:
        if isinstance(t, str) and t.startswith(prefix):
            return t.split(":", 1)[-1] if ":" in t else t
    return ""

def _first_stack_line(stack) -> str:
    if not stack:
        return ""
    return str(stack).split("\n")[0][:220]

def _parse_timestamp(raw):
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return pd.NaT
    if isinstance(raw, pd.Timestamp):
        return raw
    s = str(raw).strip()
    if not s:
        return pd.NaT
    try:
        return pd.Timestamp(s.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return raw

def flatten_event_row(ev: dict) -> dict:
    """One dict per RUM error event — becomes one row in the DataFrame."""
    attrs = ev.get("attributes") or {}
    inner = attrs.get("attributes") or {}
    err = inner.get("error") or {}
    view = inner.get("view") or {}
    issue = inner.get("issue") or {}
    session = inner.get("session") or {}
    app = inner.get("application") or {}
    geo = inner.get("geo") or {}
    dev = inner.get("device") or {}
    os_ = inner.get("os") or {}
    br = inner.get("browser") or {}
    usr = inner.get("usr") or {}
    tags = attrs.get("tags") or []

    return {
        "rum_event_id": ev.get("id"),
        "timestamp_utc": _parse_timestamp(attrs.get("timestamp")),
        "error_type": err.get("type") if err.get("type") is not None else "",
        "error_message": (err.get("message") or "")[:4000],
        "error_handling": err.get("handling"),
        "error_source": err.get("source"),
        "error_sdk_id": err.get("id"),
        "error_fingerprint": err.get("fingerprint"),
        "stack_top_frame": _first_stack_line(err.get("stack")),
        "issue_id": issue.get("id"),
        "session_id": session.get("id"),
        "service": inner.get("service"),
        "application_id": app.get("id"),
        "application_name": app.get("name") or app.get("short_name"),
        "view_url": view.get("url"),
        "view_url_path_group": view.get("url_path_group") or view.get("name"),
        "view_id": view.get("id"),
        "env": _tag_prefix(tags, "env:"),
        "version": _tag_prefix(tags, "version:"),
        "usr_name": usr.get("name"),
        "usr_id": usr.get("id"),
        "geo_country": geo.get("country") or geo.get("country_iso_code"),
        "geo_city": geo.get("city"),
        "device_type": dev.get("type"),
        "os_name": os_.get("name"),
        "os_version_major": os_.get("version_major"),
        "browser_name": br.get("name"),
        "browser_version_major": br.get("version_major"),
    }

def _rum_error_query() -> str:
    if os.environ.get("DD_RUM_QUERY"):
        q = os.environ["DD_RUM_QUERY"].strip()
    else:
        q = REAL_ERRORS_QUERY.strip()
    app_id = os.environ.get("DD_RUM_APP_ID")
    if app_id:
        q = f"{q} @application.id:{app_id}"
    return q

def _last_week_window() -> tuple[datetime, datetime]:
    """Most recent Mon 00:00 UTC -> following Sun 00:00 UTC (full Mon-Sat inclusive).

    On Sunday: returns this week's Mon-Sat (the week that just ended).
    On Mon-Sat: returns the *prior* week's Mon-Sat (since the current week
    isn't complete yet). Safe to re-run within the same week — idempotent.
    """
    today = datetime.now(timezone.utc).date()
    days_since_sunday = (today.weekday() + 1) % 7  # Mon=0..Sun=6 -> 1..0
    sunday = today - timedelta(days=days_since_sunday)
    end = datetime(sunday.year, sunday.month, sunday.day, tzinfo=timezone.utc)
    start = end - timedelta(days=6)
    return start, end

def fetch_rum_errors_dataframe() -> pd.DataFrame:
    """
    Pull RUM error events for the most recent completed Mon-Sat (UTC).

    Intended to be invoked once a week on Sunday. Re-running on Mon-Sat of the
    same week returns the same window, so safe to retry.

    Environment: DD_API_KEY, DD_APP_KEY, optional DD_RUM_QUERY, DD_RUM_APP_ID,
    DD_RUM_MAX_EVENTS (default cap 10000).
    """
    start, end = _last_week_window()
    query = _rum_error_query()
    cap = int(os.environ.get("DD_RUM_MAX_EVENTS") or "10000")
    rows: list[dict] = []
    truncated = False
    with ApiClient(configuration) as api_client:
        rum = RUMApi(api_client)
        gen = rum.list_rum_events_with_pagination(
            filter_query=query,
            filter_from=start,
            filter_to=end,
            sort=RUMSort.TIMESTAMP_DESCENDING,
            page_limit=100,
        )
        for ev in gen:
            rows.append(flatten_event_row(ev.to_dict()))
            if len(rows) >= cap:
                truncated = True
                break

    if not rows:
        df = pd.DataFrame(columns=list(flatten_event_row({}).keys()))
    else:
        df = pd.DataFrame(rows)

    return df

def summarize_rum_errors_by_type(df: pd.DataFrame) -> pd.DataFrame:
    """
    Roll up the event-level dataframe by ``error_type`` (same idea as the old
    ``grouping.types_ordered_by_count`` / per-type blocks). Empty ``error_type``
    is labeled ``(no_type)``.

    Columns: ``error_type``, ``event_count``, ``distinct_sessions``,
    ``distinct_issue_ids``, ``distinct_fingerprints``, sorted by ``event_count``
    descending.
    """
    if df.empty or "error_type" not in df.columns:
        return pd.DataFrame(
            columns=[
                "error_type",
                "event_count",
                "distinct_sessions",
                "distinct_issue_ids",
                "distinct_fingerprints",
            ]
        )

    work = df.copy()
    work["error_type"] = work["error_type"].replace("", "(no_type)")

    def _nunique_nonnull(s: pd.Series) -> int:
        s = s.dropna()
        return int(s[s.astype(str).str.len() > 0].nunique())

    g = work.groupby("error_type", dropna=False)
    out = g.agg(
        event_count=("rum_event_id", "count"),
        distinct_sessions=("session_id", lambda s: _nunique_nonnull(s)),
        distinct_issue_ids=("issue_id", lambda s: _nunique_nonnull(s)),
        distinct_fingerprints=("error_fingerprint", lambda s: _nunique_nonnull(s)),
    ).reset_index()

    out = out.sort_values("event_count", ascending=False).reset_index(drop=True)
    return out

def validate_api() -> bool:
    with ApiClient(configuration) as api_client:
        return AuthenticationApi(api_client).validate()

def main():
    if validate_api():
        df = fetch_rum_errors_dataframe()
        summary = summarize_rum_errors_by_type(df)
        print("events:", df.shape)
        print(summary.to_string())

if __name__ == "__main__":
    main()

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Pipeline: EventBridge (weekly, Sunday) -> Lambda (lambda_handler.py)
# -> SQL Server (dbo.rum_errors) -> Power BI imports the table.
# Required env vars: DD_API_KEY, DD_APP_KEY, SQL_HOST, SQL_DB, SQL_USER, SQL_PASSWORD.
# Optional: DD_RUM_QUERY, DD_RUM_APP_ID, DD_RUM_MAX_EVENTS.
