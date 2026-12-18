import os

from sqlalchemy import create_engine
from sqlalchemy.engine import URL

_DROP_COLS = ("fetch_query", "fetch_window_kind", "fetch_truncated")


def _engine():
    url = URL.create(
        "mssql+pymssql",
        username=os.environ["SQL_USER"],
        password=os.environ["SQL_PASSWORD"],
        host=os.environ["SQL_HOST"],
        port=int(os.environ.get("SQL_PORT", "1433")),
        database=os.environ["SQL_DB"],
    )
    return create_engine(url)


def write_rum_errors(df, table: str = "rum_errors") -> int:
    if df.empty:
        return 0
    cols = [c for c in df.columns if c not in _DROP_COLS]
    df[cols].to_sql(
        table,
        _engine(),
        if_exists="append",
        index=False,
        chunksize=500,
        method="multi",
    )
    return len(df)
