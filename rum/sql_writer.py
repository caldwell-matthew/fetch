import os

from sqlalchemy import DateTime, column, create_engine, inspect, select, table
from sqlalchemy.engine import URL

TABLE = "rum_errors"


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


def _clip(value, length):
    """Cut text to an NVARCHAR(length), which counts UTF-16 units: an emoji is two."""
    if not isinstance(value, str):
        return value
    return value.encode("utf-16-le", "ignore")[:length * 2].decode("utf-16-le", "ignore")


def write_rum_errors(df) -> int:
    """Append the events that are not in the table yet, all or none. Returns how many were added."""
    if df.empty:
        return 0
    t = table(TABLE, column("rum_event_id"), column("timestamp_utc", DateTime))
    first, last = df["timestamp_utc"].min(), df["timestamp_utc"].max()
    with _engine().begin() as conn:
        # shortcut: two runs at the same moment can both insert; add a unique index on rum_event_id if that happens
        known = set(conn.scalars(select(t.c.rum_event_id).where(t.c.timestamp_utc.between(first, last))))
        new = df[~df["rum_event_id"].isin(known)].copy()
        # One value longer than its column would make SQL Server reject the whole week.
        for col in inspect(conn).get_columns(TABLE):
            length = getattr(col["type"], "length", None)
            if length and col["name"] in new:
                new[col["name"]] = new[col["name"]].map(lambda v: _clip(v, length))
        new.to_sql(TABLE, conn, if_exists="append", index=False, chunksize=500, method="multi")
    return len(new)
