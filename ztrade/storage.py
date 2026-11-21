"""Explicit, additive application migrations. Legacy tables are outside this schema."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ztrade.ledger import migrate_ledger
from ztrade.market_data import migrate_market
from ztrade.sentiment import migrate_news

SCHEMA_VERSION = 1


@contextmanager
def database(path, *, create=False):
    location = Path(path).expanduser().resolve()
    if create:
        location.parent.mkdir(parents=True, exist_ok=True)
    elif not location.is_file():
        raise ValueError(f"Application database missing. Run ztrade migrate --db {location}")
    connection = sqlite3.connect(location, timeout=30)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        if create:
            connection.execute("PRAGMA journal_mode=WAL")
        else:
            check_schema(connection)
        yield connection
    finally:
        connection.close()


def check_schema(conn):
    try:
        versions = conn.execute("SELECT version FROM ztrade_schema").fetchall()
    except sqlite3.OperationalError as exc:
        raise ValueError("Application migration required. Run ztrade migrate") from exc
    if [row[0] for row in versions] != [SCHEMA_VERSION]:
        raise ValueError("Unsupported application schema version")


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS ztrade_schema (version INTEGER PRIMARY KEY)")
    if conn.execute("SELECT 1 FROM ztrade_schema").fetchone():
        check_schema(conn)
    migrate_market(conn)
    migrate_news(conn)
    migrate_ledger(conn)
    with conn:
        conn.execute("INSERT OR IGNORE INTO ztrade_schema VALUES (?)", (SCHEMA_VERSION,))
