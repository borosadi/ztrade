"""Chronological replay of a labeled, synthetic market tape."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from importlib.resources import files
from pathlib import Path

from ztrade.app import account_status, decide, require_symbol
from ztrade.broker import SimulatedAccount, simulate_fill
from ztrade.calendar import is_open, utc
from ztrade.contracts import Bar, Quote
from ztrade.ledger import Ledger
from ztrade.market_data import ingest_bars, market_as_of, record_quote
from ztrade.sentiment import (
    FinBERTAnalyzer,
    FixtureClassifier,
    NewsDocument,
    ingest_news,
)
from ztrade.storage import check_schema, migrate


def replay(settings, fixture=None, db=None):
    resource = Path(fixture) if fixture else files("ztrade").joinpath("fixtures/tsla.json")
    tape = json.loads(resource.read_text())
    symbol = tape["symbol"]
    require_symbol(settings, symbol)
    if tape["interval_minutes"] != settings.bar_minutes:
        raise ValueError("Fixture and configured bar intervals differ")
    with simulation(settings, db) as (conn, ledger, account):
        events = tape["events"]
        if not events:
            raise ValueError("Fixture requires at least one decision event")
        bars = [Bar.model_validate(row) for row in tape["initial_bars"]]
        step = timedelta(minutes=settings.bar_minutes)
        cycles, published = [], {}
        previous = None
        for event in events:
            at = utc(datetime.fromisoformat(event["as_of"]))
            if previous and at <= previous:
                raise ValueError("Fixture decision times must increase")
            eligible = [
                b
                for b in bars
                if b.start + step <= at and (previous is None or b.start + step > previous)
            ]
            if eligible:
                ingest_bars(
                    conn,
                    settings,
                    symbol,
                    eligible[0].start,
                    eligible[-1].start + step,
                    at,
                    eligible,
                    source="synthetic",
                )
            previous = at
            quote = Quote(symbol=symbol, at=at, bid=event["bid"], ask=event["ask"])
            record_quote(conn, settings, quote, at, source="synthetic")
            docs = []
            labels = {}
            if "news" in event:
                item = event["news"]
                labels[item["headline"]] = item["label"]
                first = published.setdefault(item["provider_id"], at)
                docs.append(
                    NewsDocument(
                        provider_id=item["provider_id"],
                        source="synthetic",
                        symbols=(symbol,),
                        url="https://example.invalid/" + item["provider_id"],
                        headline=item["headline"],
                        published_at=first,
                        updated_at=at,
                    )
                )
            classifier = FixtureClassifier(labels)
            ingest_news(conn, symbol, docs, at, classifier)
            if not is_open(at):
                cycles.append({"status": "closed", "as_of": at.isoformat()})
                continue
            market = market_as_of(conn, settings, symbol, at, source="synthetic")
            cycles.append(simulate_cycle(conn, ledger, account, settings, market, classifier))
        return {
            "mode": "demo",
            "source": "synthetic",
            "config_hash": settings.config_hash,
            "cycles": cycles,
            "account": account_status(ledger, settings, previous),
        }


@contextmanager
def simulation(settings, db):
    if db:
        path = Path(db).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)
    with closing(sqlite3.connect(path if db else ":memory:")) as conn:
        migrate(conn)
        yield conn, Ledger(conn, mode="demo"), SimulatedAccount(Decimal(str(settings.initial_cash)))


def simulate_cycle(inputs, ledger, account, settings, market, classifier):
    at = market.as_of
    if not ledger.reconcile(account.view(at)):
        raise ValueError("Synthetic broker and application ledger diverged")
    intent, report = decide(inputs, ledger, settings, market, classifier, tradable=True, now=at)
    if intent:
        confirmations = simulate_fill(ledger, intent, at)
        account.record(confirmations)
        report["broker_updates"] = [order.model_dump(mode="json") for order in confirmations]
    if not ledger.reconcile(account.view(at)):
        raise ValueError("Post-fill reconciliation failed")
    report["account"] = account_status(ledger, settings, at)
    return report


def replay_recording(settings, recording, symbol, start, end, db=None):
    """Replay acquisition instants with the exact version visibility of the recording."""
    require_symbol(settings, symbol)
    if not start or not end or not start < end or end - start > timedelta(days=31):
        raise ValueError("Recorded replay requires --start and --end spanning at most 31 days")
    uri = Path(recording).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as inputs:
        inputs.execute("BEGIN")
        check_schema(inputs)
        times = inputs.execute(
            """
            SELECT DISTINCT observed FROM baseline_market_attempt
            WHERE source='alpaca' AND symbol=? AND feed=? AND minutes=?
            AND observed>=? AND observed<? ORDER BY observed
        """,
            (
                symbol,
                settings.feed,
                settings.bar_minutes,
                utc(start).isoformat(timespec="microseconds"),
                utc(end).isoformat(timespec="microseconds"),
            ),
        )
        instants = [datetime.fromisoformat(row[0]) for row in times]
        if not instants:
            raise ValueError("No recorded market acquisitions in the selected interval and feed")
        with simulation(settings, db) as (_, ledger, account):
            classifier = FinBERTAnalyzer()  # model identity only; reads persisted inference
            cycles = [
                simulate_cycle(
                    inputs,
                    ledger,
                    account,
                    settings,
                    market_as_of(inputs, settings, symbol, at),
                    classifier,
                )
                for at in instants
                if is_open(at)
            ]
            return {
                "mode": "replay",
                "source": "recorded-alpaca",
                "config_hash": settings.config_hash,
                "cycles": cycles,
                "account": account_status(ledger, settings, instants[-1]),
            }
