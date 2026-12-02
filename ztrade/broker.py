"""Alpaca paper execution and offline execution of durable ledger intents."""

import os
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import monotonic
from typing import get_args
from uuid import UUID

from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, LimitOrderRequest

from ztrade.alpaca_clients import PaperTradingClient
from ztrade.ledger import AccountView, BrokerOrder, Ledger, OrderIntent
from ztrade.settings import Equity

PAPER_URL = "https://paper-api.alpaca.markets"
_OPEN = {
    "new",
    "pending_new",
    "pending_review",
    "accepted",
    "accepted_for_bidding",
    "pending_cancel",
    "done_for_day",
    "held",
}
_TERMINAL = {"filled", "canceled", "rejected", "expired"}


class BrokerUnavailable(RuntimeError):
    """The account or acknowledged order state could not be verified."""


class _Refused(Exception):
    """The submit endpoint definitively refused the request."""


def _whole(value: str) -> int:
    qty = Decimal(value)
    if not qty.is_finite() or qty < 0 or qty != qty.to_integral_value():
        raise BrokerUnavailable("unexpected broker quantity")
    return int(qty)


def _decode(order, intent: OrderIntent) -> BrokerOrder:
    if (
        order.client_order_id != intent.client_order_id
        or order.symbol != intent.symbol
        or order.side != intent.side
        or _whole(order.qty) != intent.quantity
        or order.type != "limit"
        or Decimal(order.limit_price) != intent.limit_price
        or order.time_in_force != "day"
        or order.extended_hours is not False
    ):
        raise BrokerUnavailable("broker order differs from its approved intent")
    filled = _whole(order.filled_qty)
    status = order.status.value
    if status in _OPEN:
        status = "partial" if filled else "pending"
    elif status == "partially_filled":
        status = "partial"
    elif status not in _TERMINAL:
        raise BrokerUnavailable("broker order requires manual review")
    return BrokerOrder(
        client_order_id=intent.client_order_id,
        broker_id=str(order.id),
        symbol=order.symbol,
        side=intent.side,
        quantity=intent.quantity,
        status=status,
        filled_quantity=filled,
        average_fill_price=order.filled_avg_price,
        updated_at=order.updated_at,
    )


class PaperBroker:
    """A client bound to one configured paper account, with no live endpoint override."""

    def __init__(self, api_key: str, secret_key: str, account_id: str):
        self._account_id = str(UUID(account_id))
        self._client = PaperTradingClient(api_key=api_key, secret_key=secret_key, paper=True)
        self._account()

    @classmethod
    def from_env(cls) -> "PaperBroker":
        endpoint = os.environ.get("ALPACA_BASE_URL", PAPER_URL).rstrip("/")
        if endpoint != PAPER_URL:
            raise ValueError("ALPACA_BASE_URL must select the Alpaca paper endpoint")
        names = ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER_ACCOUNT_ID")
        if any(not os.environ.get(name) for name in names):
            raise ValueError("paper mode requires " + ", ".join(names))
        return cls(*(os.environ[name] for name in names))

    def _account(self):
        try:
            account = self._client.get_account()
        except Exception:
            raise BrokerUnavailable("unable to verify paper account") from None
        if str(account.id) != self._account_id or account.currency != "USD":
            raise BrokerUnavailable("paper account identity or currency mismatch")
        return account

    @property
    def account_id(self) -> str:
        return self._account_id

    def tradable(self, symbol: str) -> bool:
        if symbol not in get_args(Equity):
            return False
        try:
            asset = self._client.get_asset(symbol)
        except Exception:
            raise BrokerUnavailable("unable to verify instrument") from None
        return (
            asset.symbol == symbol
            and asset.asset_class == "us_equity"
            and asset.status == "active"
            and asset.tradable is True
            and asset.exchange in {"NYSE", "NASDAQ"}
        )

    def available_to_sell(self, symbol: str) -> int:
        try:
            position = self._client.get_open_position(symbol)
        except APIError as exc:
            if exc.status_code == 404:
                return 0
            raise
        if (
            position.symbol != symbol
            or position.asset_class != "us_equity"
            or position.side != "long"
            or position.qty_available is None
        ):
            return 0
        return min(_whole(position.qty), _whole(position.qty_available))

    def account_view(self) -> AccountView:
        account = self._account()
        suspended = account.trade_suspended_by_user
        if suspended is None:
            suspended = self._client.get_account_configurations().suspend_trade
        if (
            account.status not in {"ACTIVE", "PAPER_ONLY"}
            or account.trading_blocked is not False
            or account.account_blocked is not False
            or suspended is not False
        ):
            raise BrokerUnavailable("paper account trading state is blocked or unknown")
        orders = self._client.get_orders(
            filter=GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
        )
        if len(orders) >= 500:
            raise BrokerUnavailable("open order list may be truncated")
        positions = self._client.get_all_positions()
        if any(p.side != "long" or p.asset_class != "us_equity" for p in positions):
            raise BrokerUnavailable("unsupported holdings in paper account")
        return AccountView(
            account_id=self._account_id,
            cash=account.cash,
            buying_power=account.buying_power,
            positions={p.symbol: _whole(p.qty) for p in positions},
            market_values={p.symbol: Decimal(p.market_value) for p in positions},
            open_order_ids=frozenset(order.client_order_id for order in orders),
            observed_at=datetime.now(timezone.utc),
        )

    def lookup(self, intent: OrderIntent) -> BrokerOrder | None:
        try:
            order = self._client.get_order_by_client_id(intent.client_order_id)
        except APIError as exc:
            if exc.status_code == 404:
                return None
            raise
        return _decode(order, intent)

    def _submit(self, intent: OrderIntent) -> BrokerOrder:
        request = LimitOrderRequest(
            symbol=intent.symbol,
            qty=intent.quantity,
            limit_price=float(intent.limit_price),
            client_order_id=intent.client_order_id,
            side=OrderSide(intent.side),
            time_in_force=TimeInForce.DAY,
            extended_hours=False,
        )
        try:
            order = self._client.submit_order(order_data=request)
        except APIError as exc:
            # A duplicate client ID can be returned as a validation error. Keep
            # that reservation until the existing order is visible by client ID.
            if exc.status_code in {400, 403, 422} and "client_order_id" not in exc.message.lower():
                raise _Refused from None
            raise
        return _decode(order, intent)

    def _cancel(self, broker_id: str) -> None:
        self._client.cancel_order_by_id(broker_id)


def _require_paper(ledger: Ledger, broker: PaperBroker) -> None:
    if ledger.mode != "paper":
        raise ValueError("paper execution requires a paper ledger")
    bound_id = ledger.status()["account_id"]
    if bound_id is not None and bound_id != broker.account_id:
        ledger.mark_unknown("paper account differs from ledger binding")
        raise BrokerUnavailable("paper account differs from ledger binding")


def reconcile_paper(ledger: Ledger, broker: PaperBroker, *, max_age_seconds: int = 60) -> bool:
    """Recover acknowledgements before comparing holdings and account reservations.

    An unacknowledged submit awaiting broker visibility is quarantined. DAY
    cancellations/expirations are polled for another two days for late fills.
    """
    _require_paper(ledger, broker)
    now = datetime.now(timezone.utc)
    try:
        for intent in ledger.intents():
            if intent.status == "filled" or (
                intent.status in _TERMINAL
                and (intent.broker_id is None or now - intent.created_at > timedelta(days=2))
            ):
                continue
            found = broker.lookup(intent)
            if found is not None:
                ledger.apply(found)
            elif intent.status == "reserved":
                if (now - intent.created_at).total_seconds() > max_age_seconds:
                    ledger.expire(intent.client_order_id)
            else:
                raise BrokerUnavailable("submitted order missing at broker")
        return ledger.reconcile(broker.account_view())
    except Exception:
        ledger.mark_unknown("unable to reconcile broker order or account state")
        return False


def submit_paper(
    ledger: Ledger,
    broker: PaperBroker,
    intent: OrderIntent,
    *,
    now: datetime,
    max_age_seconds: int,
) -> OrderIntent:
    """Use the durable client ID on both sides of a submission interruption."""
    _require_paper(ledger, broker)
    started = monotonic()
    key = intent.client_order_id
    intent = ledger.intent(key)
    if intent.status in _TERMINAL:
        return intent
    try:
        found = broker.lookup(intent)
        if found is not None:
            ledger.apply(found)
        elif intent.status != "reserved":
            raise BrokerUnavailable("awaiting broker acknowledgement")
        else:
            if not broker.tradable(intent.symbol):
                ledger.expire(key)
                return ledger.intent(key)
            # Recheck the remote account at dispatch, including external orders
            # that arrived after this intent reserved local capacity.
            matched = ledger.reconcile(broker.account_view())
            if (intent.side == "buy" and not matched) or (
                intent.side == "sell" and broker.available_to_sell(intent.symbol) < intent.quantity
            ):
                ledger.expire(key)
                return ledger.intent(key)
            current = now + timedelta(seconds=monotonic() - started)
            age = (current - intent.created_at).total_seconds()
            if not 0 <= age <= max_age_seconds:
                ledger.expire(key)
            elif ledger.mark_submitting(key, now=current):
                try:
                    ledger.apply(broker._submit(intent))
                except _Refused:
                    ledger.reject_unsent(key, "broker refused submission")
        return ledger.intent(key)
    except Exception:
        ledger.mark_unknown("submission outcome unknown; reconcile by client order ID")
        raise BrokerUnavailable(
            "submission outcome unknown; reconcile by client order ID"
        ) from None


def cancel_paper(ledger: Ledger, broker: PaperBroker, client_order_id: str) -> OrderIntent:
    """Cancellation remains available during an entry halt. Release on confirmation."""
    _require_paper(ledger, broker)
    intent = ledger.intent(client_order_id)
    if intent.status in _TERMINAL:
        return intent
    try:
        found = broker.lookup(intent)
        if found is None:
            if intent.status != "reserved":
                raise BrokerUnavailable("order awaiting acknowledgement")
            ledger.expire(client_order_id)
        else:
            ledger.apply(found)
            if found.status not in _TERMINAL:
                broker._cancel(found.broker_id)
                confirmation = broker.lookup(intent)
                if confirmation is not None:
                    ledger.apply(confirmation)
        return ledger.intent(client_order_id)
    except Exception:
        ledger.mark_unknown("unable to confirm paper cancellation")
        raise BrokerUnavailable("unable to confirm paper cancellation") from None


def simulate_fill(ledger: Ledger, intent: OrderIntent, now: datetime) -> tuple[BrokerOrder, ...]:
    """Cross the frozen quote at the decision time, no fees or extra slippage."""
    if ledger.mode not in {"demo", "replay"}:
        raise ValueError("simulator requires an offline ledger")
    intent = ledger.intent(intent.client_order_id)
    if not ledger.mark_submitting(intent.client_order_id, now=now):
        return ()
    steps = [("pending", 0)]
    if intent.quantity >= 2:
        steps.append(("partial", intent.quantity // 2))
    steps.append(("filled", intent.quantity))
    events = []
    for status, filled in steps:
        event = BrokerOrder(
            client_order_id=intent.client_order_id,
            broker_id="sim-" + intent.client_order_id,
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            status=status,
            filled_quantity=filled,
            average_fill_price=intent.limit_price if filled else None,
            updated_at=now,
        )
        ledger.apply(event)
        events.append(event)
    return tuple(events)


class SimulatedAccount:
    """Independent offline broker balances derived from each latest order report."""

    def __init__(self, initial_cash: Decimal):
        self.initial_cash = Decimal(str(initial_cash))
        self._orders: dict[str, BrokerOrder] = {}

    def record(self, events: Iterable[BrokerOrder]) -> None:
        for event in events:
            self._orders[event.client_order_id] = event

    def view(self, now: datetime) -> AccountView:
        cash = self.initial_cash
        quantities: dict[str, int] = {}
        marks: dict[str, Decimal] = {}
        pending = set()
        for key, order in self._orders.items():
            if order.status not in _TERMINAL:
                pending.add(key)
            if order.filled_quantity:
                sign = 1 if order.side == "buy" else -1
                quantity = sign * order.filled_quantity
                quantities[order.symbol] = quantities.get(order.symbol, 0) + quantity
                marks[order.symbol] = order.average_fill_price
                cash -= quantity * order.average_fill_price
        held = {symbol: qty for symbol, qty in quantities.items() if qty}
        return AccountView(
            account_id="synthetic",
            positions=held,
            cash=cash,
            buying_power=cash,
            market_values={symbol: qty * marks[symbol] for symbol, qty in held.items()},
            open_order_ids=frozenset(pending),
            observed_at=now,
        )
