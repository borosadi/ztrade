from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ztrade.contracts import (
    Action,
    Bar,
    FeatureSnapshot,
    MarketObservation,
    NewsEvidence,
    Position,
    Quality,
    Quote,
    Status,
)
from ztrade.decision import build_snapshot, propose
from ztrade.settings import Settings

NOW = datetime(2025, 11, 20, 20, 0, tzinfo=UTC)
SETTINGS = Settings(sma_bars=3, lookback_bars=3)


def snapshot(closes=(98.0, 99.0, 100.0), news=None, bar_age=0, quote_age=0):
    bars = tuple(
        Bar(
            symbol="TSLA",
            start=NOW - timedelta(minutes=15 * (len(closes) - i) + bar_age),
            open=c,
            high=c,
            low=c,
            close=c,
            volume=100,
        )
        for i, c in enumerate(closes)
    )
    market = MarketObservation(
        symbol="TSLA",
        as_of=NOW,
        bars=bars,
        quality=Quality(status=Status.OBSERVED),
        quote=Quote(symbol="TSLA", at=NOW - timedelta(seconds=quote_age), bid=100, ask=100.01),
    )
    evidence = news or NewsEvidence(
        status=Status.OBSERVED, score=0.6, newest_at=NOW, unique_count=1
    )
    return build_snapshot(market, evidence, SETTINGS)


def test_entry_and_snapshot_roundtrip():
    features = snapshot()
    frozen = FeatureSnapshot.model_validate_json(features.model_dump_json())
    pos = Position(symbol="TSLA")
    assert propose(frozen, pos, SETTINGS) == propose(features, pos, SETTINGS)
    assert propose(frozen, pos, SETTINGS).action == Action.BUY
    assert frozen.snapshot_id != snapshot(closes=(98.1, 99.0, 100.0)).snapshot_id


@pytest.mark.parametrize(
    "closes,status,action",
    [
        ((100.0,) * 3, Status.OBSERVED, Action.HOLD),
        ((100.0,), Status.INSUFFICIENT, Action.ABSTAIN),
        ((), Status.INSUFFICIENT, Action.ABSTAIN),
    ],
)
def test_flat_and_short_history(closes, status, action):
    features = snapshot(closes=closes)
    assert features.technical.status == status
    assert propose(features, Position(symbol="TSLA"), SETTINGS).action == action


@pytest.mark.parametrize(
    "features",
    [
        snapshot(quote_age=1000),
        snapshot(bar_age=-1),
        snapshot(bar_age=60),
        snapshot(news=NewsEvidence(status=Status.UNAVAILABLE)),
        snapshot(
            news=NewsEvidence(
                status=Status.OBSERVED,
                score=1,
                unique_count=1,
                newest_at=NOW + timedelta(seconds=1),
            )
        ),
        snapshot(
            news=NewsEvidence(
                status=Status.OBSERVED, score=1, unique_count=1, newest_at=NOW - timedelta(days=2)
            )
        ),
    ],
)
def test_unusable_evidence_blocks_entry(features):
    assert propose(features, Position(symbol="TSLA"), SETTINGS).action == Action.ABSTAIN


@pytest.mark.parametrize(
    "cost,holding,reason",
    [
        (120.0, 1, "protective stop"),
        (90.0, 1, "profit target"),
        (100.0, 49, "holding time"),
    ],
)
def test_protective_exits_with_missing_news(cost, holding, reason):
    features = snapshot(news=NewsEvidence(status=Status.UNAVAILABLE))
    pos = Position(
        symbol="TSLA", quantity=3, average_price=cost, opened_at=NOW - timedelta(hours=holding)
    )
    proposal = propose(features, pos, SETTINGS)
    assert proposal.action == Action.SELL
    assert reason in proposal.reasons[0]


@pytest.mark.parametrize(
    "overrides",
    [
        {"open": float("nan")},
        {"low": 102},
        {"volume": -1},
        {"open": True},
        {"volume": False},
        {"start": datetime(2025, 1, 1)},
    ],
)
def test_bar_rejects_corrupt_values(overrides):
    raw = dict(symbol="TSLA", start=NOW, open=101, high=101, low=100, close=100, volume=1)
    with pytest.raises(ValidationError):
        Bar(**(raw | overrides))


def test_protection_status_is_derived_from_confirmed_cost_and_working_orders():
    from ztrade.decision import protection_status

    p = Position(symbol="TSLA", quantity=7, average_price=100, opened_at=NOW)
    state = {
        "reconciled": True,
        "pending_orders": [],
        "positions": {"TSLA": p.model_dump(mode="json")},
    }
    detail = protection_status(SETTINGS, state, NOW)["TSLA"]
    assert detail["status"] == "evaluate_on_cycle"
    assert (detail["stop_bid"], detail["target_bid"], detail["held_hours"]) == (97.0, 106.0, 0)
    due = NOW + timedelta(hours=SETTINGS.max_holding_hours)
    assert detail["holding_due_at"] == due.isoformat()
    assert protection_status(SETTINGS, state, due)["TSLA"]["status"] == "holding_time_due"

    reduced = Settings(universe=("NET",))
    detail = protection_status(reduced, state, NOW)["TSLA"]
    assert detail["status"] == "outside_universe" and not detail["covered_by_universe"]
    state["pending_orders"].append({"symbol": "TSLA", "side": "sell", "client_order_id": "exit-1"})
    detail = protection_status(SETTINGS, state, NOW)["TSLA"]
    assert detail["status"] == "exit_pending" and detail["pending_sell_client_order_id"] == "exit-1"


def test_directional_exit_rules_and_unrelated_position():
    long = Position(symbol="TSLA", quantity=2, average_price=100, opened_at=NOW)
    negative = NewsEvidence(status=Status.OBSERVED, score=-0.25, unique_count=1, newest_at=NOW)
    assert propose(snapshot(news=negative), long, SETTINGS).reasons == (
        "negative sentiment threshold",
    )
    assert propose(snapshot(closes=(102.0, 101.0, 100.0)), long, SETTINGS).action == Action.SELL
    assert propose(snapshot(), long, SETTINGS).action == Action.HOLD
    with pytest.raises(ValueError, match="position inconsistent"):
        propose(snapshot(), Position(symbol="NET"), SETTINGS)


def test_config_and_decision_identity():
    original = snapshot()
    position = Position(symbol="TSLA")
    proposal = propose(original, position, SETTINGS)
    assert proposal.input_position == position
    assert proposal.config_hash == original.config_hash
    assert proposal.snapshot_id == original.snapshot_id
    with pytest.raises(ValueError, match="version mismatch"):
        propose(original, position, Settings())


def test_flat_decimal_closes_with_zero_confirmation_band():
    from ztrade.analysis.technical import TechnicalAnalyzer

    no_band = Settings(sma_bars=3, lookback_bars=3, technical_confirmation_bps=0)
    result = TechnicalAnalyzer().analyze(snapshot(closes=(0.1, 0.1, 0.1)).market, no_band)
    assert (result.sma, result.deviation_bps, result.direction) == (0.1, 0, "flat")
