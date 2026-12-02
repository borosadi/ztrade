"""One-feed regular-session bars and quotes with point-in-time revision history."""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from .calendar import bounds, completed_starts, session_date, utc
from .contracts import Bar, MarketObservation, Quality, Quote, Status


@dataclass(frozen=True)
class IngestCounts:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    excluded: int = 0  # well-formed time outside regular session / incomplete


def _stamp(value: datetime) -> str:
    return utc(value).isoformat(timespec="microseconds")


def _check_window(start, end, observed_at):
    if not utc(start) < utc(end) <= utc(observed_at):
        raise ValueError("expected start < end <= observation time")
    if end - start > timedelta(days=366):
        raise ValueError("backfill is limited to 366 days per request")


def migrate_market(conn: sqlite3.Connection):
    """Add only baseline tables. Legacy historical records lack feed/revision metadata."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS baseline_bar (
            id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, source TEXT NOT NULL,
            feed TEXT NOT NULL, minutes INTEGER NOT NULL, adjustment TEXT NOT NULL,
            start TEXT NOT NULL, observed TEXT NOT NULL, revision INTEGER NOT NULL,
            open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
            volume REAL NOT NULL,
            UNIQUE(symbol,source,feed,minutes,adjustment,start,revision));
        CREATE INDEX IF NOT EXISTS baseline_bar_window ON baseline_bar
            (symbol,source,feed,minutes,adjustment,start,observed);
        CREATE TABLE IF NOT EXISTS baseline_watermark (
            symbol TEXT, source TEXT, feed TEXT, minutes INTEGER, adjustment TEXT,
            last_start TEXT NOT NULL, PRIMARY KEY(symbol,source,feed,minutes,adjustment));
        CREATE TABLE IF NOT EXISTS baseline_quote (
            id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, source TEXT NOT NULL, feed TEXT NOT NULL,
            at TEXT NOT NULL, observed TEXT NOT NULL, bid REAL NOT NULL, ask REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS baseline_quote_window ON baseline_quote(symbol,source,feed,observed);
        CREATE TABLE IF NOT EXISTS baseline_market_attempt (
            id INTEGER PRIMARY KEY, symbol TEXT, source TEXT, feed TEXT, minutes INTEGER,
            observed TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL);
    """)


class AlpacaMarket:
    """alpaca-py follows next_page_token for get_stock_bars without a total limit."""

    def __init__(self, api_key: str, secret_key: str):
        from ztrade.alpaca_clients import StockClient

        self.client = StockClient(api_key, secret_key)

    def bars(self, symbol, start, end, minutes, feed):
        from alpaca.common.enums import Sort
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

        request = StockBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame(minutes, TimeFrameUnit.Minute),
            start=utc(start),
            end=utc(end) - timedelta(microseconds=1),
            adjustment=Adjustment.RAW,
            feed=DataFeed(feed),
            sort=Sort.ASC,
        )
        return self.client.get_stock_bars(request).data.get(symbol, [])

    def quote(self, symbol, feed):
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockLatestQuoteRequest

        item = self.client.get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=symbol, feed=DataFeed(feed))
        )[symbol]
        return Quote(symbol=item.symbol, at=item.timestamp, bid=item.bid_price, ask=item.ask_price)


def _key(settings, symbol, source):
    if symbol not in settings.universe:
        raise ValueError("symbol outside configured stock universe")
    return symbol, source, settings.feed, settings.bar_minutes, "raw"


_SCOPE = "symbol=? AND source=? AND feed=? AND minutes=? AND adjustment=?"


def ingest_bars(
    conn,
    settings,
    symbol: str,
    start: datetime,
    end: datetime,
    observed_at: datetime,
    bars: Iterable,
    *,
    source="synthetic",
) -> IngestCounts:
    _check_window(start, end, observed_at)
    key = _key(settings, symbol, source)
    observed = _stamp(observed_at)
    step = timedelta(minutes=settings.bar_minutes)
    previous = latest = None
    inserted = updated = unchanged = rejected = excluded = 0
    # Serialize compare/append/watermark even for connections in autocommit mode.
    conn.execute("BEGIN IMMEDIATE")
    try:
        for item in bars:
            try:
                at = utc(item.start if isinstance(item, Bar) else item.timestamp)
                if item.symbol != symbol or at < start or at >= end:
                    raise ValueError("unexpected symbol or timestamp")
                if previous is not None and at <= previous:
                    raise ValueError("duplicate or out-of-order bar")
                previous = at
                session = bounds(session_date(at))
                if not session or at < session[0] or at >= session[1] or at + step > end:
                    excluded += 1
                    continue
                if (at - session[0]) % step or at + step > session[1]:
                    raise ValueError("bar off interval grid")
                opening, high, low, close, volume = values = tuple(
                    float(getattr(item, name))
                    for name in ("open", "high", "low", "close", "volume")
                )
                if (
                    not all(math.isfinite(n) for n in values)
                    or not 0 < low <= min(opening, close) <= max(opening, close) <= high
                    or volume < 0
                    or not volume.is_integer()
                ):
                    raise ValueError("invalid OHLCV")
            except (ValueError, TypeError, OverflowError, AttributeError):
                rejected += 1
                continue
            row_key = (*key, _stamp(at))
            row = conn.execute(
                f"SELECT revision,observed,open,high,low,close,volume FROM baseline_bar "
                f"WHERE {_SCOPE} AND start=? ORDER BY revision DESC LIMIT 1",
                row_key,
            ).fetchone()
            if row and row[1] > observed:
                rejected += 1  # never backdate a revision
                continue
            latest = row_key[-1]
            if row and tuple(row[2:]) == values:
                unchanged += 1
                continue
            conn.execute(
                """INSERT INTO baseline_bar
                (symbol,source,feed,minutes,adjustment,start,observed,revision,open,high,low,close,volume)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (*row_key, observed, row[0] + 1 if row else 1, *values),
            )
            if row:
                updated += 1
            else:
                inserted += 1
        if latest:
            conn.execute(
                """INSERT INTO baseline_watermark VALUES(?,?,?,?,?,?)
                ON CONFLICT(symbol,source,feed,minutes,adjustment) DO UPDATE SET
                last_start=MAX(last_start,excluded.last_start)""",
                (*key, latest),
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return IngestCounts(inserted, updated, unchanged, rejected, excluded)


def record_quote(conn, settings, quote: Quote, observed_at, *, source="synthetic"):
    _key(settings, quote.symbol, source)
    if (
        utc(quote.at) > utc(observed_at)
        or not math.isfinite(quote.bid)
        or not math.isfinite(quote.ask)
        or not 0 < quote.bid <= quote.ask
    ):
        raise ValueError("invalid quote values or timestamp")
    with conn:
        conn.execute(
            """INSERT INTO baseline_quote(symbol,source,feed,at,observed,bid,ask)
                        VALUES(?,?,?,?,?,?,?)""",
            (
                quote.symbol,
                source,
                settings.feed,
                _stamp(quote.at),
                _stamp(observed_at),
                float(quote.bid),
                float(quote.ask),
            ),
        )


def _bar_rows(conn, key, start, end, as_of):
    return conn.execute(
        f"""
        SELECT start,revision,open,high,low,close,volume FROM (
          SELECT *, ROW_NUMBER() OVER (PARTITION BY start ORDER BY revision DESC) AS latest
          FROM baseline_bar WHERE {_SCOPE} AND start BETWEEN ? AND ? AND observed<=?
        ) WHERE latest=1 ORDER BY start
        """,
        (*key, _stamp(start), _stamp(end), _stamp(as_of)),
    ).fetchall()


def market_as_of(conn, settings, symbol, as_of, source="alpaca") -> MarketObservation:
    key = _key(settings, symbol, source)
    expected = completed_starts(as_of, settings.bar_minutes, settings.lookback_bars)
    rows = _bar_rows(conn, key, expected[0], expected[-1], as_of)
    bars = tuple(
        Bar(
            symbol=symbol,
            start=datetime.fromisoformat(start),
            open=opening,
            high=high,
            low=low,
            close=close,
            volume=int(volume),
            revision=f"{source}:{revision}",
        )
        for start, revision, opening, high, low, close, volume in rows
    )
    quote_row = conn.execute(
        """SELECT at,bid,ask FROM baseline_quote WHERE
        symbol=? AND source=? AND feed=? AND observed<=? ORDER BY at DESC,id DESC LIMIT 1""",
        (symbol, source, settings.feed, _stamp(as_of)),
    ).fetchone()
    quote = (
        Quote(
            symbol=symbol,
            at=datetime.fromisoformat(quote_row[0]),
            bid=quote_row[1],
            ask=quote_row[2],
        )
        if quote_row
        else None
    )
    attempt = conn.execute(
        """SELECT status,reason FROM baseline_market_attempt WHERE
        symbol=? AND source=? AND feed=? AND minutes=? AND observed<=?
        ORDER BY observed DESC,id DESC LIMIT 1""",
        (*key[:4], _stamp(as_of)),
    ).fetchone()
    problems = []
    if attempt and attempt[0] != Status.OBSERVED.value:
        problems.append((Status(attempt[0]), attempt[1]))
    if quote is None:
        problems.append((Status.UNAVAILABLE, "missing quote"))
    elif (as_of - quote.at).total_seconds() > settings.max_quote_age_seconds:
        problems.append((Status.STALE, "quote expired"))
    if bars:
        bar_age = as_of - bars[-1].start - timedelta(minutes=settings.bar_minutes)
        if bar_age > timedelta(minutes=settings.max_bar_age_minutes):
            problems.append((Status.STALE, "latest bar expired"))
    if tuple(b.start for b in bars) != expected:
        problems.append((Status.INSUFFICIENT, f"regular-session bars {len(bars)}/{len(expected)}"))
    quality = Quality(
        status=problems[0][0] if problems else Status.OBSERVED,
        reasons=tuple(reason for _, reason in problems),
    )
    return MarketObservation(
        symbol=symbol,
        as_of=as_of,
        bars=bars,
        quote=quote,
        source=source,
        feed=settings.feed,
        adjustment="raw",
        quality=quality,
    )


def backfill_market(
    conn, settings, symbol, start, end, provider, *, observed_at=None
) -> IngestCounts:
    now = observed_at or datetime.now(timezone.utc)
    _check_window(start, end, now)
    _key(settings, symbol, "alpaca")
    bars = provider.bars(symbol, start, end, settings.bar_minutes, settings.feed)
    return ingest_bars(
        conn,
        settings,
        symbol,
        start,
        end,
        observed_at or datetime.now(timezone.utc),
        bars,
        source="alpaca",
    )


def refresh_market(conn, settings, symbol, as_of, provider, *, clock=None) -> MarketObservation:
    """Refresh a bounded warmup window, repairing old holes and overlapping the watermark."""
    now = clock or (lambda: datetime.now(timezone.utc))
    key = _key(settings, symbol, "alpaca")
    expected = completed_starts(as_of, settings.bar_minutes, settings.lookback_bars)
    watermark = conn.execute(
        f"SELECT last_start FROM baseline_watermark WHERE {_SCOPE}", key
    ).fetchone()
    start = expected[0]
    if watermark:
        cached = {row[0] for row in _bar_rows(conn, key, start, expected[-1], as_of)}
        missing = next((at for at in expected if _stamp(at) not in cached), expected[-1])
        prior = [at for at in expected if _stamp(at) <= watermark[0]]
        if prior:
            overlap = prior[-settings.refresh_overlap_bars :][0]
            start = min(missing, overlap)
    status, reason = Status.OBSERVED, ""
    try:
        bars = provider.bars(symbol, start, as_of, settings.bar_minutes, settings.feed)
        counts = ingest_bars(conn, settings, symbol, start, as_of, now(), bars, source="alpaca")
        if counts.rejected:
            status, reason = Status.INVALID, f"rejected {counts.rejected} market rows"
        elif counts.inserted + counts.updated + counts.unchanged == 0:
            status, reason = Status.UNAVAILABLE, "no completed regular-session bars in refresh"
        quote = provider.quote(symbol, settings.feed)
        if quote.symbol != symbol:
            raise ValueError("quote symbol mismatch")
        record_quote(conn, settings, quote, now(), source="alpaca")
    except (ValueError, TypeError) as exc:
        status, reason = Status.INVALID, f"invalid market response ({type(exc).__name__})"
    except sqlite3.Error:
        raise
    except Exception as exc:
        # Provider errors are recorded without retaining headers, credentials or response bodies.
        status, reason = Status.UNAVAILABLE, f"market acquisition failed ({type(exc).__name__})"
    observed = now()
    with conn:
        conn.execute(
            """INSERT INTO baseline_market_attempt
            (symbol,source,feed,minutes,observed,status,reason) VALUES(?,?,?,?,?,?,?)""",
            (*key[:4], _stamp(observed), status.value, reason),
        )
    return market_as_of(conn, settings, symbol, observed)
