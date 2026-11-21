"""SQLite account ledger. Authorization and reservation are one write transaction."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ztrade.calendar import is_open, session_date, utc
from ztrade.contracts import Action, FeatureSnapshot, Position, Proposal, fingerprint

PositiveInt = Annotated[int, Field(gt=0, strict=True)]
NonNegativeInt = Annotated[int, Field(ge=0, strict=True)]

D = Decimal
ZERO = D("0")
CENT = D("0.01")
ACTIVE = ("reserved", "submitting", "pending", "partial")
TERMINAL = ("filled", "canceled", "rejected", "expired")


def money(value) -> Decimal:
    result = D(str(value))
    if not result.is_finite():
        raise ValueError("nonfinite monetary amount")
    return result


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    @field_validator("created_at", "updated_at", "observed_at", check_fields=False)
    @classmethod
    def aware(cls, value):
        return utc(value)


class OrderIntent(Record):
    client_order_id: str
    decision_id: str
    symbol: str
    side: Literal["buy", "sell"]
    quantity: PositiveInt
    limit_price: Decimal = Field(gt=0)
    created_at: datetime
    status: Literal[
        "reserved", "submitting", "pending", "partial", "filled", "canceled", "expired", "rejected"
    ]
    broker_id: str | None = None


class BrokerOrder(Record):
    client_order_id: str
    broker_id: str = Field(min_length=1)
    symbol: str
    side: Literal["buy", "sell"]
    quantity: PositiveInt
    status: Literal["pending", "partial", "filled", "canceled", "expired", "rejected"]
    filled_quantity: NonNegativeInt
    average_fill_price: Decimal | None = Field(default=None, gt=0)
    updated_at: datetime


class Fill(Record):
    client_order_id: str
    cumulative_quantity: PositiveInt
    quantity: PositiveInt
    notional: Decimal = Field(gt=0)
    realized_pnl: Decimal
    observed_fill_at: datetime


class AccountView(Record):
    account_id: str = Field(min_length=1)
    cash: Decimal
    buying_power: Decimal = Field(ge=0)
    positions: dict[str, Annotated[int, Field(strict=True)]]
    open_order_ids: frozenset[str]
    market_values: dict[str, Decimal] = Field(default_factory=dict)
    observed_at: datetime


class RiskResult(Record):
    approved: bool
    reason: str
    intent: OrderIntent | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS stock_accounts (
 mode TEXT PRIMARY KEY, account_id TEXT, initial_cash TEXT, cash TEXT, buying_power TEXT,
 realized TEXT NOT NULL DEFAULT '0', healthy INTEGER NOT NULL DEFAULT 0,
 reason TEXT NOT NULL DEFAULT 'awaiting first reconciliation', observed_at TEXT,
 broker_positions TEXT NOT NULL DEFAULT '{}', market_values TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS stock_positions (
 mode TEXT NOT NULL, symbol TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity>0),
 cost TEXT NOT NULL, opened_at TEXT NOT NULL, PRIMARY KEY(mode,symbol));
CREATE TABLE IF NOT EXISTS stock_configurations (config_hash TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_snapshots (snapshot_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_decisions (
 mode TEXT NOT NULL, decision_id TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES stock_snapshots,
 payload TEXT NOT NULL, reason TEXT NOT NULL, approved INTEGER NOT NULL,
 PRIMARY KEY(mode,decision_id));
CREATE TABLE IF NOT EXISTS stock_intents (
 client_order_id TEXT PRIMARY KEY, mode TEXT NOT NULL, decision_id TEXT NOT NULL, symbol TEXT NOT NULL,
 side TEXT NOT NULL CHECK(side IN ('buy','sell')), quantity INTEGER NOT NULL CHECK(quantity>0),
 limit_price TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
 session TEXT NOT NULL, broker_id TEXT, broker_updated_at TEXT, filled INTEGER NOT NULL DEFAULT 0,
 notional TEXT NOT NULL DEFAULT '0', detail TEXT, UNIQUE(mode,decision_id),
 FOREIGN KEY(mode,decision_id) REFERENCES stock_decisions(mode,decision_id));
CREATE TABLE IF NOT EXISTS stock_fills (
 client_order_id TEXT NOT NULL REFERENCES stock_intents, cumulative_quantity INTEGER NOT NULL,
 quantity INTEGER NOT NULL, notional TEXT NOT NULL, realized_pnl TEXT NOT NULL,
 observed_fill_at TEXT NOT NULL, session TEXT NOT NULL, PRIMARY KEY(client_order_id,cumulative_quantity));
CREATE INDEX IF NOT EXISTS stock_intents_mode_status ON stock_intents(mode,status);
"""


def migrate_ledger(conn: sqlite3.Connection) -> None:
    """Add only namespaced baseline tables, preserving historical records."""
    conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nCOMMIT;")


class Ledger:
    def __init__(self, conn: sqlite3.Connection, mode: str = "demo"):
        if mode not in {"paper", "demo", "replay"}:
            raise ValueError("unsupported trading mode")
        self.db = conn
        self.mode = mode
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("PRAGMA foreign_keys = ON")
        with self.transaction():
            conn.execute("INSERT OR IGNORE INTO stock_accounts(mode) VALUES(?)", (mode,))

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _account(self):
        return self.db.execute("SELECT * FROM stock_accounts WHERE mode=?", (self.mode,)).fetchone()

    def _position(self, symbol):
        return self.db.execute(
            "SELECT * FROM stock_positions WHERE mode=? AND symbol=?", (self.mode, symbol)
        ).fetchone()

    def position(self, symbol: str) -> Position:
        row = self._position(symbol)
        if not row:
            return Position(symbol=symbol)
        return Position(
            symbol=symbol,
            quantity=row["quantity"],
            opened_at=row["opened_at"],
            average_price=float(D(row["cost"]) / row["quantity"]),
        )

    def _positions(self):
        return list(
            self.db.execute(
                "SELECT * FROM stock_positions WHERE mode=? ORDER BY symbol", (self.mode,)
            )
        )

    def _orders(self, active=False):
        sql = "SELECT * FROM stock_intents WHERE mode=?"
        if active:
            sql += " AND status IN ('reserved','submitting','partial','pending')"
        return list(self.db.execute(sql + " ORDER BY created_at,client_order_id", (self.mode,)))

    @staticmethod
    def _intent(row) -> OrderIntent:
        return OrderIntent(**{key: row[key] for key in OrderIntent.model_fields})

    def _order(self, client_order_id):
        row = self.db.execute(
            "SELECT * FROM stock_intents WHERE mode=? AND client_order_id=?",
            (self.mode, client_order_id),
        ).fetchone()
        if row is None:
            raise ValueError("unknown order intent")
        return row

    def intent(self, client_order_id: str) -> OrderIntent:
        return self._intent(self._order(client_order_id))

    def intents(self) -> list[OrderIntent]:
        return [self._intent(row) for row in self._orders()]

    def pending(self) -> list[OrderIntent]:
        return [self._intent(row) for row in self._orders(active=True)]

    def mark_unknown(self, reason: str):
        with self.transaction():
            self.db.execute(
                "UPDATE stock_accounts SET healthy=0,reason=?,broker_positions='{}' WHERE mode=?",
                (reason, self.mode),
            )

    def reconcile(self, view: AccountView) -> bool:
        """A new ledger can bind only to a flat, order-free account with positive cash."""
        with self.transaction():
            account = self._account()
            positions = {r["symbol"]: r["quantity"] for r in self._positions()}
            broker_positions = {k: v for k, v in view.positions.items() if v}
            active = self._orders(active=True)
            known = {r["client_order_id"] for r in active}
            confirmed = {r["client_order_id"] for r in active if r["broker_id"]}
            reason = ""
            if account["account_id"] is None:
                if broker_positions or view.open_order_ids or view.cash <= 0 or active:
                    reason = "bootstrap requires positive cash and a flat account without orders"
                else:
                    self.db.execute(
                        "UPDATE stock_accounts SET account_id=?,initial_cash=?,cash=? WHERE mode=?",
                        (view.account_id, str(view.cash), str(view.cash), self.mode),
                    )
            elif account["account_id"] != view.account_id:
                reason = "broker account identity mismatch"
            elif account["observed_at"] and utc(view.observed_at) < datetime.fromisoformat(
                account["observed_at"]
            ):
                reason = "out-of-order account observation"
            elif abs(D(account["cash"]) - view.cash) > CENT or positions != broker_positions:
                reason = "broker cash or positions diverge"
            elif not confirmed <= view.open_order_ids <= known:
                reason = "broker open orders diverge"
            elif any(
                row["status"] == "submitting" and row["client_order_id"] not in view.open_order_ids
                for row in active
            ):
                reason = "submission outcome unknown"
            if (
                reason and reason != "broker cash or positions diverge"
            ) or not view.open_order_ids <= known:
                # Inventory can be committed to unknown orders or belong to another account.
                broker_positions = {}
            self.db.execute(
                """UPDATE stock_accounts SET healthy=?,reason=?,buying_power=?,observed_at=?,
                   broker_positions=?,market_values=? WHERE mode=?""",
                (
                    int(not reason),
                    reason or "matched",
                    str(view.buying_power),
                    view.observed_at.isoformat(),
                    json.dumps(broker_positions, sort_keys=True),
                    json.dumps({k: str(v) for k, v in view.market_values.items()}, sort_keys=True),
                    self.mode,
                ),
            )
            return not reason

    def status(self) -> dict:
        account = self._account()
        fills = self.db.execute(
            """SELECT count(*) FROM stock_fills JOIN stock_intents USING(client_order_id)
                                   WHERE mode=?""",
            (self.mode,),
        ).fetchone()[0]
        return {
            "mode": self.mode,
            "account_id": account["account_id"],
            "reconciled": bool(account["healthy"]),
            "reconciliation_reason": account["reason"],
            "cash": account["cash"],
            "realized_pnl": account["realized"],
            "fill_count": fills,
            "positions": {
                p["symbol"]: self.position(p["symbol"]).model_dump(mode="json")
                for p in self._positions()
            },
            "pending_orders": [order.model_dump(mode="json") for order in self.pending()],
        }

    def _size_entry(self, snapshot, settings, now, price, pending, account):
        if not account["healthy"] or not account["observed_at"]:
            return 0, "account unreconciled"
        age = (now - datetime.fromisoformat(account["observed_at"])).total_seconds()
        if age < 0 or age > max(60, settings.max_quote_age_seconds):
            return 0, "account reconciliation stale"
        if snapshot.market.quality.status != "observed" or snapshot.technical.status != "observed":
            return 0, "required market or technical data unavailable"
        bars = snapshot.market.bars
        if len(bars) < settings.lookback_bars:
            return 0, "insufficient completed bars"
        last_end = bars[-1].start + timedelta(minutes=settings.bar_minutes)
        if not timedelta(0) <= now - last_end <= timedelta(minutes=settings.max_bar_age_minutes):
            return 0, "bar stale or incomplete"
        news = snapshot.news
        if (
            news.status != "observed"
            or news.score is None
            or news.newest_at is None
            or news.unique_count < settings.min_news_count
            or not timedelta(0)
            <= now - news.newest_at
            <= timedelta(hours=settings.news_max_age_hours)
        ):
            return 0, "sentiment evidence insufficient or stale"
        day = session_date(now).isoformat()
        trades = self.db.execute(
            "SELECT count(*) FROM stock_intents WHERE mode=? AND side='buy' AND session=?",
            (self.mode, day),
        ).fetchone()[0]
        if trades >= settings.max_daily_trades:
            return 0, "daily entry count reached"
        daily_realized = sum(
            (
                D(row[0])
                for row in self.db.execute(
                    """SELECT f.realized_pnl FROM stock_fills f JOIN stock_intents i USING(client_order_id)
               WHERE i.mode=? AND f.session=?""",
                    (self.mode, day),
                )
            ),
            ZERO,
        )
        if daily_realized <= -D(account["initial_cash"]) * money(settings.daily_loss_fraction):
            return 0, "daily realized loss limit reached"
        positions = self._positions()
        if any(r["symbol"] == snapshot.symbol for r in positions):
            return 0, "already long"
        if len({r["symbol"] for r in [*positions, *pending]}) >= settings.max_positions:
            return 0, "concurrent position limit reached"
        marks = json.loads(account["market_values"])
        if self.mode == "paper" and any(money(marks.get(r["symbol"], 0)) <= 0 for r in positions):
            return 0, "missing portfolio market value"
        exposure = sum(
            (max(D(r["cost"]), money(marks.get(r["symbol"], 0))) for r in positions), ZERO
        )
        marked_value = sum((money(marks.get(r["symbol"], r["cost"])) for r in positions), ZERO)
        equity = D(account["cash"]) + marked_value
        reserved = sum(
            (
                D(r["limit_price"]) * (r["quantity"] - r["filled"])
                for r in pending
                if r["side"] == "buy"
            ),
            ZERO,
        )
        # Buying power can already reflect broker holds; subtracting all reservations is conservative.
        capacity = min(D(account["cash"]), D(account["buying_power"])) - reserved
        capacity = min(
            capacity,
            equity * money(settings.max_position_fraction),
            equity * money(settings.max_total_exposure_fraction) - exposure - reserved,
            equity * money(settings.risk_per_trade_fraction) / money(settings.stop_loss_fraction),
        )
        quantity = max(0, int(capacity / price))
        return (
            quantity,
            "authorized" if quantity else "insufficient cash, buying power or exposure capacity",
        )

    def _assess(self, proposal, snapshot, settings, tradable, now):
        if (
            proposal.snapshot_id != snapshot.snapshot_id
            or proposal.config_hash != settings.config_hash
            or snapshot.config_hash != proposal.config_hash
            or proposal.strategy_version != snapshot.strategy_version
            or proposal.symbol != snapshot.symbol
            or proposal.as_of != snapshot.as_of
        ):
            return "decision input provenance mismatch", 0, ZERO
        if proposal.action not in {Action.BUY, Action.SELL}:
            return proposal.action.value, 0, ZERO
        if proposal.input_position and proposal.input_position != self.position(proposal.symbol):
            return "position changed since decision", 0, ZERO
        if tradable is not True or snapshot.symbol not in settings.universe or not is_open(now):
            return "instrument or session unavailable", 0, ZERO
        quote = snapshot.market.quote
        if not quote or quote.symbol != snapshot.symbol:
            return "missing symbol quote", 0, ZERO
        if not timedelta(0) <= now - quote.at <= timedelta(seconds=settings.max_quote_age_seconds):
            return "quote stale or in future", 0, ZERO
        if (
            snapshot.as_of > now
            or quote.at > snapshot.as_of
            or snapshot.market.as_of != snapshot.as_of
            or snapshot.market.symbol != snapshot.symbol
        ):
            return "decision or quote in future", 0, ZERO
        bid, ask = money(quote.bid), money(quote.ask)
        if bid <= 0 or ask < bid:
            return "invalid quote", 0, ZERO
        buy = proposal.action == Action.BUY
        px = ask if buy else bid
        tick = CENT if px >= 1 else D("0.0001")
        price = px.quantize(tick, rounding=ROUND_CEILING if buy else ROUND_FLOOR)
        if price <= 0:
            return "invalid equity tick", 0, ZERO
        pending = self._orders(active=True)
        if any(row["symbol"] == snapshot.symbol for row in pending):
            return "symbol already has a pending intent", 0, ZERO
        account = self._account()
        if buy:
            if (ask - bid) * 20000 / (bid + ask) > money(settings.max_spread_bps):
                return "quote spread exceeds limit", 0, ZERO
            qty, reason = self._size_entry(snapshot, settings, now, price, pending, account)
        else:
            if not account["observed_at"] or not timedelta(0) <= now - datetime.fromisoformat(
                account["observed_at"]
            ) <= timedelta(seconds=max(60, settings.max_quote_age_seconds)):
                return "no recent sellable inventory check", 0, ZERO
            qty = self.position(snapshot.symbol).quantity
            if not account["healthy"]:
                qty = min(qty, json.loads(account["broker_positions"]).get(snapshot.symbol, 0))
            reason = "authorized" if qty > 0 else "no verified long position"
        return reason, max(0, qty), price

    def authorize(
        self,
        proposal: Proposal,
        snapshot: FeatureSnapshot,
        settings,
        *,
        tradable: bool,
        now: datetime,
    ) -> RiskResult:
        """Freeze input and decision, evaluate risk, and reserve capacity under one lock."""
        now = utc(now)
        if snapshot.snapshot_id != fingerprint(
            snapshot.model_dump(mode="json", exclude={"snapshot_id"})
        ):
            raise ValueError("snapshot differs from its frozen identity")
        if proposal.decision_id != fingerprint(
            proposal.model_dump(mode="json", exclude={"decision_id"})
        ):
            raise ValueError("decision differs from its frozen identity")
        snapshot_json = snapshot.model_dump_json()
        payload = proposal.model_dump_json()
        with self.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO stock_configurations VALUES(?,?)",
                (settings.config_hash, settings.model_dump_json()),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO stock_snapshots VALUES(?,?)",
                (snapshot.snapshot_id, snapshot_json),
            )
            saved = self.db.execute(
                "SELECT payload FROM stock_snapshots WHERE snapshot_id=?", (snapshot.snapshot_id,)
            ).fetchone()[0]
            if saved != snapshot_json:
                raise ValueError("snapshot identity collision")
            existing = self.db.execute(
                "SELECT * FROM stock_decisions WHERE mode=? AND decision_id=?",
                (self.mode, proposal.decision_id),
            ).fetchone()
            if existing:
                if existing["payload"] != payload:
                    raise ValueError("decision identity collision")
                if proposal.config_hash != settings.config_hash:
                    return RiskResult(approved=False, reason="decision configuration changed")
                row = self.db.execute(
                    "SELECT * FROM stock_intents WHERE mode=? AND decision_id=?",
                    (self.mode, proposal.decision_id),
                ).fetchone()
                return RiskResult(
                    approved=bool(existing["approved"]),
                    reason=existing["reason"],
                    intent=self._intent(row) if row else None,
                )
            reason, qty, price = self._assess(proposal, snapshot, settings, tradable, now)
            self.db.execute(
                "INSERT INTO stock_decisions VALUES(?,?,?,?,?,?)",
                (
                    self.mode,
                    proposal.decision_id,
                    snapshot.snapshot_id,
                    payload,
                    reason,
                    int(qty > 0),
                ),
            )
            intent = None
            if qty:
                identifier = hashlib.sha256(
                    f"{self.mode}:{proposal.decision_id}".encode()
                ).hexdigest()[:40]
                client_id = f"zt-{identifier}"
                expires = snapshot.market.quote.at + timedelta(
                    seconds=settings.max_quote_age_seconds
                )
                self.db.execute(
                    """INSERT INTO stock_intents(client_order_id,mode,decision_id,symbol,side,quantity,
                                  limit_price,status,created_at,expires_at,session) VALUES(?,?,?,?,?,?,?,'reserved',?,?,?)""",
                    (
                        client_id,
                        self.mode,
                        proposal.decision_id,
                        proposal.symbol,
                        proposal.action.value,
                        qty,
                        str(price),
                        now.isoformat(),
                        expires.isoformat(),
                        session_date(now).isoformat(),
                    ),
                )
                intent = self.intent(client_id)
            return RiskResult(approved=bool(qty), reason=reason, intent=intent)

    def mark_submitting(self, client_order_id: str, now: datetime | None = None) -> bool:
        now = utc(now or datetime.now().astimezone())
        with self.transaction():
            row = self._order(client_order_id)
            if row["status"] != "reserved":
                return False
            if (
                now > datetime.fromisoformat(row["expires_at"])
                or not is_open(now)
                or session_date(now).isoformat() != row["session"]
            ):
                self._state(client_order_id, "expired", "authorization expired")
                return False
            if now < datetime.fromisoformat(row["created_at"]):
                return False
            account = self._account()
            if row["side"] == "buy" and not account["healthy"]:
                self._state(client_order_id, "expired", "authorization revoked: account unknown")
                return False
            if row["side"] == "sell":
                available = self.position(row["symbol"]).quantity
                if not account["healthy"]:
                    available = min(
                        available, json.loads(account["broker_positions"]).get(row["symbol"], 0)
                    )
                if row["quantity"] > available:
                    self._state(
                        client_order_id, "expired", "verified inventory changed before submission"
                    )
                    return False
            self._state(client_order_id, "submitting", "dispatch claimed")
            return True

    def _state(self, client_order_id, status, detail):
        self.db.execute(
            "UPDATE stock_intents SET status=?,detail=? WHERE client_order_id=? AND mode=?",
            (status, detail, client_order_id, self.mode),
        )

    def expire(self, client_order_id: str):
        with self.transaction():
            if self._order(client_order_id)["status"] == "reserved":
                self._state(client_order_id, "expired", "unused authorization expired")

    def reject_unsent(self, client_order_id: str, reason: str):
        with self.transaction():
            row = self._order(client_order_id)
            if row["status"] != "submitting" or row["broker_id"] or row["filled"]:
                raise ValueError("cannot locally reject a broker order")
            self._state(client_order_id, "rejected", reason)

    def apply(self, order: BrokerOrder) -> None:
        """Post only the increase in cumulative confirmed fill notional and quantity."""
        try:
            with self.transaction():
                self._apply(order)
        except (ArithmeticError, ValueError):
            self.mark_unknown("broker order conflicts with ledger")
            raise

    def _apply(self, order: BrokerOrder):
        row = self._order(order.client_order_id)
        if (order.symbol, order.side, order.quantity) != (
            row["symbol"],
            row["side"],
            row["quantity"],
        ):
            raise ValueError("broker order does not match intent")
        if row["broker_id"] and row["broker_id"] != order.broker_id:
            raise ValueError("changed broker identity")
        cum = order.filled_quantity
        if (
            cum > order.quantity
            or (order.status == "filled" and cum != order.quantity)
            or (order.status == "partial" and not 0 < cum < order.quantity)
            or (cum > 0 and order.average_fill_price is None)
        ):
            raise ValueError("inconsistent broker fill quantities or price")
        older = bool(
            row["broker_updated_at"]
            and order.updated_at < datetime.fromisoformat(row["broker_updated_at"])
        )
        if cum < row["filled"]:
            if older:
                return
            raise ValueError("cumulative fill quantity decreased")
        notional = (order.average_fill_price or ZERO) * cum
        if cum == row["filled"] and notional != D(row["notional"]):
            if older:
                return
            raise ValueError("broker corrected previously booked notional")
        if cum > row["filled"]:
            delta = cum - row["filled"]
            value = notional - D(row["notional"])
            if value <= 0:
                raise ValueError("invalid incremental fill notional")
            self._book(order, delta, value, row["session"])
        if cum == row["quantity"]:
            status = "filled"
        elif row["status"] in TERMINAL or older:
            status = row["status"]
        elif order.status in TERMINAL:
            status = order.status
        else:
            status = "partial" if cum else "pending"
        observed = max(order.updated_at.isoformat(), row["broker_updated_at"] or "")
        self.db.execute(
            """UPDATE stock_intents SET status=?,broker_id=?,filled=?,notional=?,broker_updated_at=?
                           WHERE client_order_id=?""",
            (status, order.broker_id, cum, str(notional), observed, order.client_order_id),
        )

    def _book(self, order, delta, value, day):
        pos = self._position(order.symbol)
        count = pos["quantity"] if pos else 0
        cost = D(pos["cost"]) if pos else ZERO
        opened = pos["opened_at"] if pos else order.updated_at.isoformat()
        pnl = ZERO
        if order.side == "buy":
            balance_change = -value
            cost += value
            count += delta
        else:
            if delta > count:
                raise ValueError("sell fill exceeds booked holdings")
            basis = cost if delta == count else cost * delta / count
            pnl = value - basis
            cost -= basis
            count -= delta
            balance_change = value
        if count:
            self.db.execute(
                """INSERT INTO stock_positions VALUES(?,?,?,?,?) ON CONFLICT(mode,symbol)
                               DO UPDATE SET quantity=excluded.quantity,cost=excluded.cost""",
                (self.mode, order.symbol, count, str(cost), opened),
            )
        else:
            self.db.execute(
                "DELETE FROM stock_positions WHERE mode=? AND symbol=?", (self.mode, order.symbol)
            )
        account = self._account()
        self.db.execute(
            "UPDATE stock_accounts SET cash=?,realized=? WHERE mode=?",
            (
                str(D(account["cash"]) + balance_change),
                str(D(account["realized"]) + pnl),
                self.mode,
            ),
        )
        fill = Fill(
            client_order_id=order.client_order_id,
            cumulative_quantity=order.filled_quantity,
            quantity=delta,
            notional=value,
            realized_pnl=pnl,
            observed_fill_at=order.updated_at,
        )
        self.db.execute(
            "INSERT INTO stock_fills VALUES(?,?,?,?,?,?,?)",
            (
                fill.client_order_id,
                fill.cumulative_quantity,
                fill.quantity,
                str(fill.notional),
                str(fill.realized_pnl),
                fill.observed_fill_at.isoformat(),
                day,
            ),
        )  # DAY orders execute only in their authorized regular session.
