"""Adapter boundary tests use the real SDK request classes and on-disk ledger."""

import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderStatus
from alpaca.trading.models import Order, TradeAccount

from ztrade import broker as execution
from ztrade.contracts import Bar, MarketObservation, NewsEvidence, Quality, Quote
from ztrade.decision import build_snapshot, propose
from ztrade.ledger import AccountView, Ledger, migrate_ledger
from ztrade.settings import Settings

AT = datetime(2025, 11, 20, 20, tzinfo=UTC)
ACCOUNT_ID = "7cea7a09-d118-4442-b7e7-20eab59046fa"


def api_error(status, message):
    import json

    return APIError(
        json.dumps({"message": message, "code": status * 10000}),
        NS(response=NS(status_code=status)),
    )


class TradingAPI:
    def __init__(self):
        self.orders = {}
        self.positions = []
        self.calls = 0
        self.lose_response = False
        self.refuse = False
        self.account = TradeAccount(
            id=ACCOUNT_ID,
            account_number="test",
            status="ACTIVE",
            currency="USD",
            cash="100000",
            buying_power="100000",
            account_blocked=False,
            trading_blocked=False,
            trade_suspended_by_user=False,
        )

    def get_account(self):
        return self.account

    def get_orders(self, filter):
        assert filter.status == "open" and filter.limit == 500
        return [o for o in self.orders.values() if o.status == OrderStatus.NEW]

    def get_asset(self, symbol):
        return NS(
            symbol=symbol,
            exchange="NASDAQ",
            status="active",
            tradable=True,
            asset_class="us_equity",
        )

    def get_all_positions(self):
        return self.positions

    def get_open_position(self, symbol):
        return next(p for p in self.positions if p.symbol == symbol)

    def get_order_by_client_id(self, client_order_id):
        if client_order_id not in self.orders:
            raise api_error(404, "order not found")
        return self.orders[client_order_id]

    def submit_order(self, order_data):
        self.calls += 1
        if self.refuse:
            raise api_error(403, "insufficient buying power")
        order = NS(**order_data.model_dump(exclude_none=True))
        order.id = uuid4()
        order.limit_price = str(order.limit_price)
        order.qty = str(order.qty)
        order.filled_avg_price = None
        order.filled_qty = "0"
        order.updated_at = AT
        order.status = OrderStatus.NEW
        order = Order(**vars(order), created_at=AT, submitted_at=AT, order_class="simple")
        self.orders[order.client_order_id] = order
        if self.lose_response:
            raise TimeoutError()
        return order

    def cancel_order_by_id(self, order_id):
        for order in self.orders.values():
            if str(order.id) == order_id:
                order.status = OrderStatus.CANCELED
                return
        raise AssertionError("unknown broker order ID")


@pytest.fixture
def paper(monkeypatch):
    api = TradingAPI()

    def client(*, api_key, secret_key, paper):
        assert paper is True
        return api

    monkeypatch.setattr(execution, "PaperTradingClient", client)
    monkeypatch.setenv("ALPACA_API_KEY", "test")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test")
    monkeypatch.setenv("ALPACA_PAPER_ACCOUNT_ID", ACCOUNT_ID)
    monkeypatch.setenv("ALPACA_BASE_URL", execution.PAPER_URL)
    return execution.PaperBroker.from_env(), api


def reserved(path):
    conn = sqlite3.connect(path)
    migrate_ledger(conn)
    ledger = Ledger(conn, "paper")
    view = AccountView(
        account_id=ACCOUNT_ID,
        cash=100000,
        buying_power=100000,
        positions={},
        open_order_ids=frozenset(),
        observed_at=AT,
    )
    assert ledger.reconcile(view)
    cfg, snapshot = features(AT, 0.7)
    decision = propose(snapshot, ledger.position("TSLA"), cfg)
    auth = ledger.authorize(decision, snapshot, cfg, now=AT, tradable=True)
    assert auth.approved, auth.reason
    return ledger, auth.intent


def test_acceptance_crash_restart_recovery_and_cancel(tmp_path, paper):
    broker, api = paper
    path = tmp_path / "paper.sqlite"
    ledger, intent = reserved(path)
    api.lose_response = True
    with pytest.raises(execution.BrokerUnavailable):
        execution.submit_paper(ledger, broker, intent, now=AT, max_age_seconds=90)
    assert ledger.intent(intent.client_order_id).status == "submitting"
    assert ledger.position("TSLA").quantity == 0
    assert not ledger.status()["reconciled"]
    ledger.db.close()

    recovered = Ledger(sqlite3.connect(path), "paper")
    assert execution.reconcile_paper(recovered, broker)
    assert recovered.intent(intent.client_order_id).status == "pending"
    assert recovered.status()["cash"] == "100000"
    # Retrying the original dispatch finds the broker's one pending order.
    execution.submit_paper(recovered, broker, intent, now=AT, max_age_seconds=90)
    assert api.calls == 1
    recovered.mark_unknown("manual halt")
    assert execution.cancel_paper(recovered, broker, intent.client_order_id).status == "canceled"
    assert recovered.pending() == []
    assert execution.reconcile_paper(recovered, broker)
    assert recovered.position("TSLA").quantity == 0


def test_refusal_and_stale_intents(tmp_path, paper):
    broker, api = paper
    ledger, intent = reserved(tmp_path / "stale")
    old = execution.submit_paper(
        ledger, broker, intent, now=AT + timedelta(seconds=91), max_age_seconds=90
    )
    assert old.status == "expired"
    assert api.calls == 0
    ledger, intent = reserved(tmp_path / "refused")
    api.refuse = True
    result = execution.submit_paper(ledger, broker, intent, now=AT, max_age_seconds=90)
    assert result.status == "rejected"
    assert ledger.position("TSLA").quantity == 0
    assert ledger.pending() == []


def test_missing_acknowledgement_preserves_reservation(tmp_path, paper):
    broker, api = paper
    ledger, intent = reserved(tmp_path / "unknown")
    ledger.mark_submitting(intent.client_order_id, now=AT)
    assert not execution.reconcile_paper(ledger, broker)
    with pytest.raises(execution.BrokerUnavailable):
        execution.submit_paper(ledger, broker, intent, now=AT, max_age_seconds=90)
    assert ledger.pending()[0].status == "submitting"
    assert api.calls == 0


def test_paper_endpoint_account_and_asset_guards(paper, monkeypatch):
    broker, api = paper
    assert broker.tradable("TSLA")
    assert not broker.tradable("SPY")
    assert not broker.tradable("BTC/USD")
    monkeypatch.setenv("ALPACA_BASE_URL", "https://api.alpaca.markets")
    with pytest.raises(ValueError):
        execution.PaperBroker.from_env()
    monkeypatch.setenv("ALPACA_BASE_URL", execution.PAPER_URL)
    api.account.id = uuid4()
    with pytest.raises(execution.BrokerUnavailable):
        execution.PaperBroker.from_env()


def test_partial_report_preserves_price_precision(tmp_path, paper):
    broker, api = paper
    ledger, intent = reserved(tmp_path / "partial")
    execution.submit_paper(ledger, broker, intent, now=AT, max_age_seconds=90)
    order = api.orders[intent.client_order_id]
    order.filled_qty = "3"
    order.filled_avg_price = "100.008"
    order.status = OrderStatus.PARTIALLY_FILLED
    for _ in range(2):
        ledger.apply(broker.lookup(intent))
    assert ledger.position("TSLA").quantity == 3
    assert Decimal(ledger.status()["cash"]) == Decimal("99699.976")
    order.symbol = "PLTR"
    with pytest.raises(execution.BrokerUnavailable):
        broker.lookup(intent)


def features(at, score):
    cfg = Settings(sma_bars=3, lookback_bars=3)
    bars = tuple(
        Bar(
            symbol="TSLA",
            start=at - timedelta(minutes=15 * (3 - i)),
            open=c,
            high=c,
            low=c,
            close=c,
            volume=5,
        )
        for i, c in enumerate([98, 99, 100])
    )
    market = MarketObservation(
        symbol="TSLA",
        as_of=at,
        bars=bars,
        quality=Quality(status="observed"),
        quote=Quote(symbol="TSLA", at=at, bid=100, ask=100.01),
    )
    news = NewsEvidence(status="observed", score=score, newest_at=at, unique_count=1)
    snapshot = build_snapshot(market, news, cfg)
    return cfg, snapshot


def test_external_sell_between_risk_and_dispatch_cannot_oversell(tmp_path, paper, monkeypatch):
    broker, api = paper
    exit_time = AT + timedelta(seconds=10)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return exit_time

    monkeypatch.setattr(execution, "datetime", Clock)
    ledger, intent = reserved(tmp_path / "external-order")
    execution.submit_paper(ledger, broker, intent, now=AT, max_age_seconds=90)
    order = api.orders[intent.client_order_id]
    order.status, order.filled_qty, order.filled_avg_price = (
        OrderStatus.FILLED,
        str(intent.quantity),
        "100",
    )
    api.account.cash = str(100000 - intent.quantity * 100)
    api.positions = [
        NS(
            symbol="TSLA",
            qty=str(intent.quantity),
            qty_available=str(intent.quantity),
            market_value=str(intent.quantity * 100),
            side="long",
            asset_class="us_equity",
        )
    ]
    assert execution.reconcile_paper(ledger, broker)
    cfg, snap = features(exit_time, -0.7)
    proposal = propose(snap, ledger.position("TSLA"), cfg)
    exit_intent = ledger.authorize(proposal, snap, cfg, now=exit_time, tradable=True).intent
    assert exit_intent.side == "sell"

    api.orders["external-order"] = NS(client_order_id="external-order", status=OrderStatus.NEW)
    api.positions[0].qty_available = "0"
    result = execution.submit_paper(ledger, broker, exit_intent, now=exit_time, max_age_seconds=90)
    assert result.status == "expired"
    assert api.calls == 1  # Only the original entry reached submission.
    assert not ledger.status()["reconciled"]
    assert ledger.position("TSLA").quantity == intent.quantity


def test_optional_trade_suspension_requires_configuration_confirmation(paper, monkeypatch):
    broker, api = paper
    api.account.trade_suspended_by_user = None
    monkeypatch.setattr(
        api, "get_account_configurations", lambda: NS(suspend_trade=False), raising=False
    )
    assert broker.account_view().account_id == ACCOUNT_ID
    monkeypatch.setattr(api, "get_account_configurations", lambda: NS(suspend_trade=True))
    with pytest.raises(execution.BrokerUnavailable):
        broker.account_view()


def test_paper_account_rebinding_blocks_submit_and_cancel(tmp_path, paper, monkeypatch):
    _, api = paper
    ledger, intent = reserved(tmp_path / "bound")
    api.account.id = uuid4()
    monkeypatch.setenv("ALPACA_PAPER_ACCOUNT_ID", str(api.account.id))
    other = execution.PaperBroker.from_env()
    with pytest.raises(execution.BrokerUnavailable, match="binding"):
        execution.submit_paper(ledger, other, intent, now=AT, max_age_seconds=90)
    with pytest.raises(execution.BrokerUnavailable, match="binding"):
        execution.cancel_paper(ledger, other, intent.client_order_id)
    assert not ledger.status()["reconciled"]
    assert api.calls == 0


def test_run_once_paper_contract_through_mocked_sdk(tmp_path, paper, monkeypatch):
    from ztrade import alpaca_clients, app, market_data
    from ztrade.sentiment import FixtureClassifier, news
    from ztrade.storage import database, migrate

    _, api = paper
    at = AT
    headline = "Synthetic TSLA entry"
    db = tmp_path / "paper.sqlite"
    with database(db, create=True) as conn:
        migrate(conn)
    cfg = Settings(lookback_bars=3, sma_bars=3)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return at

    class StockData:
        def get_stock_bars(self, req):
            assert req.feed.value == "iex"
            rows = [
                NS(
                    symbol="TSLA",
                    timestamp=at - timedelta(minutes=15 * (3 - i)),
                    open=c,
                    high=c,
                    low=c,
                    close=c,
                    volume=100,
                )
                for i, c in enumerate([98, 99, 100])
            ]
            return NS(data={"TSLA": rows})

        def get_stock_latest_quote(self, req):
            return {"TSLA": NS(symbol="TSLA", timestamp=at, bid_price=100, ask_price=100.01)}

    class NewsAPI:
        def get(self, path, data):
            assert path == "/news" and data["symbols"] == "TSLA"
            return {
                "news": [
                    {
                        "id": 1,
                        "source": "mock",
                        "symbols": ["TSLA"],
                        "url": "https://example.invalid/tsla",
                        "created_at": AT,
                        "updated_at": at,
                        "headline": headline,
                    }
                ]
            }

    for module in (execution, news, market_data):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(app, "utc_now", lambda: at)
    monkeypatch.setattr(alpaca_clients, "StockClient", lambda *args: StockData())
    monkeypatch.setattr(alpaca_clients, "EquityNewsClient", lambda *args: NewsAPI())
    classifier = FixtureClassifier(
        {"Synthetic TSLA entry": "positive", "Synthetic TSLA exit": "negative"}
    )
    monkeypatch.setattr(app, "FinBERTAnalyzer", lambda: classifier)

    entered = app.run_once(cfg, db, mode="paper", symbol="TSLA")
    assert entered["proposal"]["action"] == "buy", entered
    assert entered["account"]["reconciled"]
    assert entered["account"]["positions"] == {}
    assert entered["account"]["pending_orders"][0]["status"] == "pending"
    entry = next(iter(api.orders.values()))
    qty = int(Decimal(entry.qty))
    entry.status, entry.filled_qty, entry.filled_avg_price = OrderStatus.FILLED, entry.qty, "100"
    api.account.cash = str(100000 - qty * 100)
    api.positions = [
        NS(
            symbol="TSLA",
            qty=str(qty),
            qty_available=str(qty),
            side="long",
            asset_class="us_equity",
            market_value=str(qty * 100),
        )
    ]
    held = app.reconcile(cfg, db)
    assert held["reconciled"]
    assert held["positions"]["TSLA"]["quantity"] == qty

    at += timedelta(minutes=15)
    headline = "Synthetic TSLA exit"
    sold = app.run_once(cfg, db, mode="paper", symbol="TSLA")
    assert sold["proposal"]["action"] == "sell", sold
    assert sold["account"]["pending_orders"][0]["side"] == "sell"
    exit_order = list(api.orders.values())[-1]
    exit_order.status, exit_order.filled_qty = OrderStatus.FILLED, exit_order.qty
    exit_order.filled_avg_price, exit_order.updated_at = "100", at
    api.positions = []
    api.account.cash = "100000"
    flat = app.reconcile(cfg, db)
    assert flat["reconciled"] and not flat["positions"] and not flat["pending_orders"]
    assert flat["cash"] == "100000" and flat["fill_count"] == 2
    assert api.calls == 2


def test_wire_gateway_timeout_is_not_retried_by_sdk(monkeypatch):
    from alpaca.trading.requests import LimitOrderRequest
    from requests import Response

    client = execution.PaperTradingClient(api_key="test", secret_key="test", paper=True)
    attempts = []

    def gateway_timeout(method, url, **options):
        attempts.append((method, url, options["timeout"]))
        response = Response()
        response.status_code = 504
        response._content = b'{"code":50400000,"message":"gateway timeout"}'
        return response

    monkeypatch.setattr(client._session, "request", gateway_timeout)
    order = LimitOrderRequest(
        symbol="TSLA", qty=1, side="buy", time_in_force="day", limit_price=100
    )
    with pytest.raises(APIError):
        client.submit_order(order)
    assert attempts == [("POST", execution.PAPER_URL + "/v2/orders", (5, 20))]
