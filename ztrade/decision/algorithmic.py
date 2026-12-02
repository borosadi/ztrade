"""Long/flat strategy. The account ledger owns share sizing and reservations."""

from datetime import datetime, timedelta
from decimal import Decimal

from ztrade.analysis.technical import TechnicalAnalyzer
from ztrade.contracts import (
    Action,
    FeatureSnapshot,
    MarketObservation,
    NewsEvidence,
    Position,
    Proposal,
    Status,
    fingerprint,
)
from ztrade.settings import Settings

STRATEGY_VERSION = "news-sma-long-flat/1"


def build_snapshot(
    market: MarketObservation, news: NewsEvidence, settings: Settings
) -> FeatureSnapshot:
    if market.symbol not in settings.universe:
        raise ValueError("observation symbol outside research universe")
    if market.feed != settings.feed or market.adjustment != "raw":
        raise ValueError("observation feed or adjustment differs from configuration")
    technical = TechnicalAnalyzer().analyze(market, settings)
    snapshot = FeatureSnapshot(
        snapshot_id="",
        strategy_version=STRATEGY_VERSION,
        config_hash=settings.config_hash,
        as_of=market.as_of,
        symbol=market.symbol,
        market=market,
        news=news,
        technical=technical,
    )
    digest = fingerprint(snapshot.model_dump(mode="json", exclude={"snapshot_id"}))
    return snapshot.model_copy(update={"snapshot_id": digest})


def _quote_ready(snapshot: FeatureSnapshot, settings: Settings) -> bool:
    quote = snapshot.market.quote
    return quote is not None and timedelta(0) <= snapshot.as_of - quote.at <= timedelta(
        seconds=settings.max_quote_age_seconds
    )


def _news_quality(snapshot: FeatureSnapshot, settings: Settings) -> Status:
    news = snapshot.news
    if news.status != Status.OBSERVED:
        return news.status
    if news.unique_count < settings.min_news_count or news.score is None or news.newest_at is None:
        return Status.INSUFFICIENT
    age = snapshot.as_of - news.newest_at
    if age < timedelta(0):
        return Status.INVALID
    if age > timedelta(hours=settings.news_max_age_hours):
        return Status.STALE
    return Status.OBSERVED


def _price_bounds(position: Position, settings: Settings) -> tuple[float, float]:
    cost = Decimal(str(position.average_price))
    stop = cost * (1 - Decimal(str(settings.stop_loss_fraction)))
    target = cost * (1 + Decimal(str(settings.take_profit_fraction)))
    return float(stop), float(target)


def protection_status(settings: Settings, ledger_status: dict, as_of: datetime) -> dict:
    """Describe cycle-evaluated exits from confirmed holdings and durable intents."""
    pending_sells = {
        order["symbol"]: order["client_order_id"]
        for order in ledger_status["pending_orders"]
        if order["side"] == "sell"
    }
    protection = {}
    for symbol, payload in ledger_status["positions"].items():
        position = Position.model_validate(payload)
        stop, target = _price_bounds(position, settings)
        due = position.opened_at + timedelta(hours=settings.max_holding_hours)
        covered = symbol in settings.universe
        status = "evaluate_on_cycle"
        if symbol in pending_sells:
            status = "exit_pending"
        elif not covered:
            status = "outside_universe"
        elif as_of >= due:
            status = "holding_time_due"
        protection[symbol] = {
            "status": status,
            "stop_bid": stop,
            "target_bid": target,
            "held_hours": (as_of - position.opened_at).total_seconds() / 3600,
            "holding_due_at": due.isoformat(),
            "covered_by_universe": covered,
            "pending_sell_client_order_id": pending_sells.get(symbol),
            "reconciled": ledger_status["reconciled"],
        }
    return protection


def _rule(snapshot: FeatureSnapshot, position: Position, settings: Settings) -> tuple[Action, str]:
    quote_ready = _quote_ready(snapshot, settings)
    technical = snapshot.technical
    news_quality = _news_quality(snapshot, settings)
    score = snapshot.news.score

    if position.quantity:
        if quote_ready:
            bid = snapshot.market.quote.bid
            stop, target = _price_bounds(position, settings)
            if bid <= stop:
                return Action.SELL, "protective stop crossed at bid"
            if bid >= target:
                return Action.SELL, "profit target crossed at bid"
        if snapshot.as_of - position.opened_at >= timedelta(hours=settings.max_holding_hours):
            return Action.SELL, "maximum elapsed holding time"
        if news_quality == Status.OBSERVED and score <= settings.exit_sentiment:
            return Action.SELL, "negative sentiment threshold"
        if technical.status == Status.OBSERVED and technical.direction == "bearish":
            return Action.SELL, "close below SMA confirmation band"
        if not quote_ready:
            return Action.HOLD, "protective price check unavailable"
        return Action.HOLD, "within protective bounds; no observed exit signal"

    if snapshot.market.quality.status != Status.OBSERVED:
        return Action.ABSTAIN, f"market {snapshot.market.quality.status.value}"
    if not quote_ready:
        return Action.ABSTAIN, "fresh quote required"
    if technical.status != Status.OBSERVED:
        return Action.ABSTAIN, f"technical {technical.status.value}"
    if news_quality != Status.OBSERVED:
        return Action.ABSTAIN, f"news {news_quality.value}"
    if score >= settings.entry_sentiment and technical.direction == "bullish":
        return Action.BUY, "positive news and close above SMA confirmation band"
    return Action.HOLD, "entry thresholds not met"


def propose(snapshot: FeatureSnapshot, position: Position, settings: Settings) -> Proposal:
    if (
        snapshot.config_hash != settings.config_hash
        or snapshot.strategy_version != STRATEGY_VERSION
    ):
        raise ValueError("snapshot configuration or strategy version mismatch")
    if snapshot.symbol != position.symbol or (
        position.opened_at and position.opened_at > snapshot.as_of
    ):
        raise ValueError("position inconsistent with snapshot")
    action, reason = _rule(snapshot, position, settings)
    proposal = Proposal(
        decision_id="",
        snapshot_id=snapshot.snapshot_id,
        strategy_version=STRATEGY_VERSION,
        config_hash=settings.config_hash,
        symbol=snapshot.symbol,
        as_of=snapshot.as_of,
        action=action,
        reasons=(reason,),
        input_position=position,
    )
    inputs = proposal.model_dump(mode="json", exclude={"decision_id"})
    return proposal.model_copy(update={"decision_id": fingerprint(inputs)})
