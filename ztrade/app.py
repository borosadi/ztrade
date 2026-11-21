"""Application entry points shared by the CLI and Airflow workers."""

from __future__ import annotations

import os
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from ztrade.broker import PaperBroker, reconcile_paper, submit_paper
from ztrade.calendar import is_open
from ztrade.decision import build_snapshot, propose, protection_status
from ztrade.ledger import Ledger
from ztrade.market_data import AlpacaMarket, backfill_market, refresh_market
from ztrade.sentiment import FinBERTAnalyzer, acquire_news, news_evidence
from ztrade.storage import database


def utc_now():
    return datetime.now(timezone.utc)


def require_symbol(settings, symbol):
    if symbol not in settings.universe:
        raise ValueError(f"{symbol!r} is outside the configured research universe")


def market_client():
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise ValueError("Set ALPACA_API_KEY and ALPACA_SECRET_KEY for Alpaca data access")
    return AlpacaMarket(key, secret)


def decide(conn, ledger, settings, market, classifier, *, tradable, now):
    news = news_evidence(
        conn,
        market.symbol,
        market.as_of,
        lookback_hours=settings.news_lookback_hours,
        max_age_hours=settings.news_max_age_hours,
        min_documents=settings.min_news_count,
        classifier=classifier,
    )
    snapshot = build_snapshot(market, news, settings)
    proposal = propose(snapshot, ledger.position(market.symbol), settings)
    result = ledger.authorize(proposal, snapshot, settings, tradable=tradable, now=now)
    report = {
        "as_of": market.as_of.isoformat(),
        "market": market.quality.model_dump(mode="json"),
        "news": news.model_dump(mode="json"),
        "proposal": proposal.model_dump(mode="json"),
        "risk": result.model_dump(mode="json"),
    }
    return result.intent if result.approved else None, report


def account_status(ledger, settings, at):
    state = ledger.status()
    return {**state, "protection": protection_status(settings, state, at)}


def run_once(settings, ledger_path, mode="demo", symbol="TSLA"):
    require_symbol(settings, symbol)
    if mode == "demo":
        from ztrade.replay import replay

        if symbol != "TSLA":
            raise ValueError("The bundled synthetic fixture covers TSLA")
        return replay(settings)
    if mode != "paper":
        raise ValueError("Supported modes are demo and paper")
    if not is_open(utc_now()):
        return {"symbol": symbol, "status": "closed"}
    with database(ledger_path) as conn:
        ledger = Ledger(conn, mode="paper")
        broker = PaperBroker.from_env()
        reconcile_paper(ledger, broker)
        classifier = FinBERTAnalyzer()
        end = utc_now()
        acquire_news(
            conn, symbol, end - timedelta(hours=settings.news_lookback_hours), end, classifier
        )
        tradable = broker.tradable(symbol)
        reconcile_paper(ledger, broker)
        market = refresh_market(conn, settings, symbol, utc_now(), market_client())
        now = utc_now()
        if not is_open(now):
            return {"symbol": symbol, "status": "closed"}
        intent, report = decide(
            conn, ledger, settings, market, classifier, tradable=tradable, now=now
        )
        if intent:
            submit_paper(
                ledger,
                broker,
                intent,
                now=utc_now(),
                max_age_seconds=settings.max_quote_age_seconds,
            )
            reconcile_paper(ledger, broker)
            report["broker_order"] = ledger.intent(intent.client_order_id).model_dump(mode="json")
        return {
            "status": "completed",
            **report,
            "account": account_status(ledger, settings, utc_now()),
        }


def reconcile(settings, ledger_path):
    with database(ledger_path) as conn:
        ledger = Ledger(conn, mode="paper")
        reconcile_paper(ledger, PaperBroker.from_env())
        return account_status(ledger, settings, utc_now())


def backfill(settings, path, symbol, start, end):
    require_symbol(settings, symbol)
    if not start < end <= utc_now() or end - start > timedelta(days=31):
        raise ValueError("Backfill requires a past interval of at most 31 days")
    with database(path) as conn:
        counts = backfill_market(conn, settings, symbol, start, end, market_client())
        classifier = FinBERTAnalyzer()
        acquisition = acquire_news(conn, symbol, start, end, classifier)
        coverage = news_evidence(
            conn,
            symbol,
            utc_now(),
            classifier=classifier,
            lookback_hours=settings.news_lookback_hours,
            max_age_hours=settings.news_max_age_hours,
            min_documents=settings.min_news_count,
        )
        return {
            "symbol": symbol,
            "bars": asdict(counts),
            "news_acquisition": acquisition.value,
            "current_news": coverage.model_dump(mode="json"),
        }
