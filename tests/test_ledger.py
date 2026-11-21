"""Exercise the transaction and broker update boundaries with real SQLite files."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from pydantic import ValidationError

from ztrade.contracts import (
    Action,
    Bar,
    MarketObservation,
    NewsEvidence,
    Quality,
    Quote,
    fingerprint,
)
from ztrade.decision import build_snapshot, propose
from ztrade.ledger import AccountView, BrokerOrder, Ledger, migrate_ledger
from ztrade.settings import Settings

NOW = datetime(2025, 11, 20, 19, tzinfo=UTC)
BASE = Settings(
    lookback_bars=3,
    sma_bars=3,
    max_position_fraction=0.5,
    max_total_exposure_fraction=0.5,
    risk_per_trade_fraction=0.1,
)


def account(now=NOW, cash="10000", positions=None, orders=(), account_id="paper-1"):
    return AccountView(
        account_id=account_id,
        cash=cash,
        buying_power=cash,
        positions=positions or {},
        open_order_ids=frozenset(orders),
        observed_at=now,
    )


@pytest.fixture()
def book(tmp_path):
    path = tmp_path / "accounts.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE market_bars (original TEXT)")
        db.execute("INSERT INTO market_bars VALUES ('legacy')")
        migrate_ledger(db)
        migrate_ledger(db)
        assert db.execute("SELECT original FROM market_bars").fetchone()[0] == "legacy"
        ledger = Ledger(db, "paper")
        assert ledger.reconcile(account())
        yield ledger, path


def decide(
    ledger,
    *,
    now=NOW,
    action=None,
    symbol="TSLA",
    settings=BASE,
    close=100,
    at=None,
    evidence=None,
    tradable=True,
    corrupt_id=False,
    **overrides,
):
    bars = tuple(
        Bar(
            symbol=symbol,
            start=now - timedelta(minutes=15 * (3 - i)),
            open=c,
            high=c,
            low=c,
            close=c,
            volume=10,
        )
        for i, c in enumerate([close - 2, close - 1, close])
    )
    market = MarketObservation(
        symbol=symbol,
        as_of=now,
        bars=bars,
        quote=Quote(symbol=symbol, at=at or now, bid=close, ask=close),
        quality=Quality(status="observed"),
    )
    evidence = evidence or NewsEvidence(status="observed", score=0.8, newest_at=now, unique_count=3)
    snapshot = build_snapshot(market, evidence, settings)
    proposal = propose(snapshot, ledger.position(symbol), settings)
    if action:
        proposal = proposal.model_copy(update={"action": action})
        if not corrupt_id:
            proposal = proposal.model_copy(
                update={
                    "decision_id": fingerprint(
                        proposal.model_dump(mode="json", exclude={"decision_id"})
                    )
                }
            )
    return ledger.authorize(proposal, snapshot, settings, tradable=tradable, now=now, **overrides)


def update(intent, status, filled, price, now=NOW):
    return BrokerOrder(
        client_order_id=intent.client_order_id,
        broker_id=intent.client_order_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        status=status,
        filled_quantity=filled,
        average_fill_price=price,
        updated_at=now,
    )


def test_partial_sell_terminal_retries_and_restart(book):
    ledger, path = book
    buy = decide(ledger).intent
    assert buy.quantity == 50
    assert ledger.mark_submitting(buy.client_order_id, now=NOW)
    assert not ledger.mark_submitting(buy.client_order_id, now=NOW)
    ledger.apply(update(buy, "pending", 0, None))
    assert Decimal(ledger.status()["cash"]) == 10000 and ledger.position("TSLA").quantity == 0
    partial = update(buy, "partial", 10, "97")
    ledger.apply(partial)
    ledger.apply(partial)
    ledger.apply(update(buy, "filled", 50, "98", NOW + timedelta(seconds=1)))
    ledger.apply(partial)  # delayed report from before completion
    assert Decimal(ledger.status()["cash"]) == 5100
    assert ledger.position("TSLA").average_price == 98
    with sqlite3.connect(path) as db:
        restored = Ledger(db, "paper")
        now = NOW + timedelta(minutes=15)
        assert restored.reconcile(account(now, "5100", {"TSLA": 50}))
        sell = decide(restored, now=now, close=105, action=Action.SELL).intent
        assert sell.quantity == 50
        part_sell = update(sell, "partial", 10, "105", now)
        restored.apply(part_sell)
        restored.apply(part_sell)
        restored.apply(update(sell, "canceled", 10, "105", now))
        assert restored.pending() == []
        assert restored.position("TSLA").quantity == 40
        assert Decimal(restored.status()["realized_pnl"]) == 70
        # A later broker report increases cumulative quantity after cancellation.
        restored.apply(update(sell, "canceled", 12, "105", now + timedelta(seconds=5)))
        assert restored.position("TSLA").quantity == 38
        assert Decimal(restored.status()["cash"]) == 6360
        assert restored.status()["fill_count"] == 4
        assert restored.reconcile(account(now + timedelta(seconds=6), "6360.00", {"TSLA": 38}))


def test_account_wide_authorization_serialized(book):
    _, path = book
    barrier = Barrier(2)

    def authorize(symbol):
        with sqlite3.connect(path) as db:
            ledger = Ledger(db, "paper")
            barrier.wait()
            return decide(ledger, symbol=symbol)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(authorize, ["TSLA", "NET"]))
    assert sorted(r.approved for r in results) == [False, True]
    assert [r.intent.quantity for r in results if r.approved] == [50]


def test_rejection_releases_cash_and_count_rolls(book):
    ledger, _ = book
    settings = BASE.model_copy(update={"max_daily_trades": 1})
    intent = decide(ledger, settings=settings).intent
    assert decide(ledger, settings=settings).intent == intent
    assert ledger.mark_submitting(intent.client_order_id, now=NOW)
    ledger.reject_unsent(intent.client_order_id, "broker refused")
    assert ledger.status()["cash"] == "10000" and ledger.pending() == []
    result = decide(ledger, settings=settings, symbol="PLTR")
    assert not result.approved and "count" in result.reason
    tomorrow = NOW + timedelta(days=1)
    assert ledger.reconcile(account(tomorrow))
    assert decide(ledger, settings=settings, now=tomorrow, symbol="PLTR").approved


def test_realized_loss_gate_and_exit_available_during_halt(book):
    ledger, _ = book
    buy = decide(ledger).intent
    ledger.apply(update(buy, "filled", buy.quantity, "100"))
    next_bar = NOW + timedelta(minutes=15)
    assert not ledger.reconcile(account(next_bar, "4999", {"TSLA": 50}))
    sell = decide(ledger, now=next_bar, close=70).intent
    assert sell and sell.side == "sell"
    ledger.apply(update(sell, "filled", sell.quantity, "70", next_bar))
    assert ledger.reconcile(account(next_bar, "8500"))
    rejected = decide(ledger, now=next_bar, symbol="PLTR")
    assert not rejected.approved and "loss" in rejected.reason
    tomorrow = NOW + timedelta(days=1)
    assert ledger.reconcile(account(tomorrow, "8500"))
    assert decide(ledger, now=tomorrow).approved


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"at": NOW - timedelta(minutes=5)}, "quote stale"),
        ({"evidence": NewsEvidence(status="unavailable")}, "sentiment evidence"),
        ({"tradable": False}, "instrument"),
    ],
)
def test_risk_rechecks_data_before_reservation(book, kwargs, reason):
    ledger, _ = book
    result = decide(ledger, action=Action.BUY, **kwargs)
    assert not result.approved and reason in result.reason and not ledger.pending()


def test_unrecognized_account_and_orders_halt_entries(book):
    ledger, _ = book
    assert not ledger.reconcile(account(account_id="other"))
    assert not decide(ledger).approved
    assert not ledger.reconcile(account(orders=("external-order",)))
    assert "diverge" in ledger.status()["reconciliation_reason"]


def test_closed_session_and_expired_quote_at_dispatch(book):
    ledger, _ = book
    intent = decide(ledger).intent
    assert not ledger.mark_submitting(intent.client_order_id, now=NOW + timedelta(minutes=2))
    assert not ledger.pending() and ledger.intent(intent.client_order_id).status == "expired"
    saturday = NOW + timedelta(days=2)
    assert ledger.reconcile(account(saturday))
    assert not decide(ledger, now=saturday).approved


def test_bad_broker_update_preserves_balances(book):
    ledger, _ = book
    intent = decide(ledger).intent
    with pytest.raises(ValidationError):
        update(intent, "partial", 1, "NaN")
    with pytest.raises(ValueError, match="quantities"):
        ledger.apply(update(intent, "filled", intent.quantity + 2, "100"))
    assert not ledger.status()["reconciled"]
    assert ledger.status()["cash"] == "10000"


def test_config_snapshot_and_nonexecuting_proposals_remain_auditable(book):
    ledger, _ = book
    held = decide(ledger, action=Action.HOLD)
    assert not held.approved and held.reason == "hold"
    later = NOW + timedelta(seconds=2)
    abstained = decide(ledger, now=later, evidence=NewsEvidence(status="unavailable"))
    assert not abstained.approved and abstained.reason == "abstain"
    stored = ledger.db.execute(
        "SELECT payload FROM stock_configurations WHERE config_hash=?", (BASE.config_hash,)
    ).fetchone()[0]
    assert Settings.model_validate_json(stored) == BASE
    assert (
        ledger.db.execute("""SELECT COUNT(*) FROM stock_decisions JOIN stock_snapshots
                                USING(snapshot_id)""").fetchone()[0]
        == 2
    )
    assert ledger.status()["fill_count"] == 0
    with pytest.raises(ValueError, match="frozen identity"):
        decide(
            ledger, action=Action.SELL, corrupt_id=True
        )  # proposal changed across task boundaries


def test_untracked_broker_orders_cannot_double_sell(book):
    ledger, _ = book
    buy = decide(ledger).intent
    ledger.apply(update(buy, "filled", buy.quantity, "100"))
    later = NOW + timedelta(minutes=15)
    assert not ledger.reconcile(account(later, "5000", {"TSLA": 50}, orders=("external-order",)))
    result = decide(ledger, now=later, close=90)
    assert not result.approved and "no verified long" in result.reason
