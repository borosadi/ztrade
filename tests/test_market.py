from datetime import datetime, timedelta
from sqlite3 import connect
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ztrade.calendar import completed_starts, is_open, session_date
from ztrade.contracts import Quote, Status
from ztrade.market_data import (
    AlpacaMarket,
    IngestCounts,
    backfill_market,
    ingest_bars,
    market_as_of,
    migrate_market,
    record_quote,
    refresh_market,
)
from ztrade.settings import Settings


def instant(s):
    return datetime.fromisoformat(s)


END = instant("2025-03-10T14:30:00+00:00")
STEP = timedelta(minutes=15)
START = END - 4 * STEP
CONFIG = Settings(lookback_bars=4, sma_bars=4, refresh_overlap_bars=1)


def raw(start, close=100):
    return SimpleNamespace(
        symbol="TSLA", timestamp=start, open=100, high=110, low=90, close=close, volume=10
    )


def quote(at):
    return Quote(symbol="TSLA", at=at, bid=99.99, ask=100.01)


@pytest.fixture
def conn():
    with connect(":memory:") as db:
        migrate_market(db)
        migrate_market(db)
        yield db


def test_sessions_cover_holidays_half_days_weekend_and_dst():
    assert is_open(instant("2025-03-07T14:30:00+00:00"))
    assert not is_open(instant("2025-03-07T14:29:59+00:00"))
    assert is_open(instant("2025-03-10T13:30:00+00:00"))
    assert not is_open(instant("2025-03-08T15:00:00+00:00"))
    assert not is_open(instant("2025-11-27T15:00:00+00:00"))
    assert is_open(instant("2025-11-28T17:59:59+00:00"))
    assert not is_open(instant("2025-11-28T18:00:00+00:00"))
    assert completed_starts(instant("2025-12-01T14:44:59+00:00"), 15, 1)[0] == instant(
        "2025-11-28T17:45:00+00:00"
    )
    assert session_date(instant("2025-03-11T01:00:00+00:00")).isoformat() == "2025-03-10"
    with pytest.raises(ValueError, match="timezone-aware"):
        is_open(datetime(2025, 1, 2))


def test_revision_counts_and_frozen_reconstruction(conn):
    rows = [raw(START + i * STEP) for i in range(4)]
    assert ingest_bars(conn, CONFIG, "TSLA", START, END, END, rows) == IngestCounts(inserted=4)
    record_quote(conn, CONFIG, quote(END), END)
    frozen = market_as_of(conn, CONFIG, "TSLA", END, "synthetic")
    assert frozen.quality.status == Status.OBSERVED
    assert frozen.bars[-1].close == 100
    revised = END + timedelta(seconds=2)
    rows[-1] = raw(END - STEP, close=105)
    assert ingest_bars(conn, CONFIG, "TSLA", START, END, revised, rows) == IngestCounts(
        unchanged=3, updated=1
    )
    snapshot = market_as_of(conn, CONFIG, "TSLA", revised, "synthetic")
    assert snapshot.bars[-1].close == 105 and snapshot.bars[-1].revision == "synthetic:2"
    assert market_as_of(conn, CONFIG, "TSLA", END, "synthetic") == frozen
    rows[-1] = raw(END - STEP, close=100)
    assert ingest_bars(conn, CONFIG, "TSLA", START, END, revised + STEP, rows).updated == 1
    assert market_as_of(conn, CONFIG, "TSLA", revised, "synthetic") == snapshot
    assert (
        market_as_of(
            conn, CONFIG.model_copy(update={"feed": "sip"}), "TSLA", revised, "synthetic"
        ).quality.status
        != Status.OBSERVED
    )


def test_incomplete_duplicate_nonfinite_misaligned_and_bad_ohlc(conn):
    rows = [
        raw(START - STEP),
        raw(START),
        raw(START),
        raw(START + STEP, float("inf")),
        raw(START + 2 * STEP, 80),
        raw(START + 3 * STEP + timedelta(minutes=1)),
        raw(END),
    ]
    result = ingest_bars(
        conn,
        CONFIG,
        "TSLA",
        START - STEP,
        END + timedelta(minutes=2),
        END + timedelta(minutes=2),
        rows,
    )
    assert result == IngestCounts(inserted=1, rejected=4, excluded=2)
    record_quote(conn, CONFIG, quote(END), END)
    assert (
        market_as_of(conn, CONFIG, "TSLA", END, "synthetic").quality.status == Status.INSUFFICIENT
    )
    future = END + timedelta(minutes=7)
    assert market_as_of(conn, CONFIG, "TSLA", future, "synthetic").quality.status == Status.STALE
    with pytest.raises(ValueError):
        record_quote(conn, CONFIG, quote(future), END)


def test_refresh_uses_overlap_checks_feed_and_flags_failed_requests(conn):
    provider = Mock()
    provider.bars.side_effect = lambda symbol, start, end, *args: [
        raw(t) for t in completed_starts(end, 15, 4) if t >= start
    ]
    provider.quote.return_value = quote(END)
    observed = refresh_market(conn, CONFIG, "TSLA", END, provider, clock=lambda: END)
    assert observed.quality.status == Status.OBSERVED
    second = END + STEP
    provider.quote.return_value = quote(second)
    assert (
        refresh_market(conn, CONFIG, "TSLA", second, provider, clock=lambda: second).quality.status
        == Status.OBSERVED
    )
    assert provider.bars.call_args.args == ("TSLA", END - STEP, second, 15, "iex")
    assert provider.quote.call_count == 2
    provider.quote.side_effect = PermissionError("SIP entitlement denied")
    failed = refresh_market(conn, CONFIG, "TSLA", second, provider, clock=lambda: second)
    assert failed.quality.status == Status.UNAVAILABLE
    assert failed.quality == market_as_of(conn, CONFIG, "TSLA", second).quality


def test_repair_holes_behind_watermark(conn):
    partial = [raw(START), raw(START + 2 * STEP), raw(START + 3 * STEP)]
    ingest_bars(conn, CONFIG, "TSLA", START, END, END, partial, source="alpaca")
    provider = Mock()
    provider.quote.return_value = quote(END)
    provider.bars.return_value = [raw(START + STEP)]
    result = refresh_market(conn, CONFIG, "TSLA", END, provider, clock=lambda: END)
    assert result.quality.status == Status.OBSERVED
    assert provider.bars.call_args.args[1] == START + STEP


def test_actual_sdk_request_and_token_pagination(conn, monkeypatch):
    provider = AlpacaMarket("fixture-key", "fixture-secret")
    calls = []

    def response(path, data):
        calls.append(dict(data))
        n = len(calls)
        start = START + (n - 1) * STEP
        bar = dict(t=start.isoformat(), o=100, h=102, l=98, c=100, v=10, n=2, vw=100)
        return {"bars": {"TSLA": [bar]}, "next_page_token": "token-2" if n == 1 else None}

    monkeypatch.setattr(provider.client, "get", response)
    counts = backfill_market(conn, CONFIG, "TSLA", START, END, provider, observed_at=END)
    assert counts == IngestCounts(inserted=2)
    assert len(calls) == 2 and calls[1]["page_token"] == "token-2"
    assert calls[0]["feed"] == "iex" and calls[0]["adjustment"] == "raw"
    assert str(calls[0]["timeframe"]) == "15Min"
    assert calls[0]["sort"] == "asc"
    with pytest.raises(ValueError):
        backfill_market(
            conn, CONFIG, "TSLA", START - timedelta(days=400), END, provider, observed_at=END
        )
