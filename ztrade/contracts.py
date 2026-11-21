"""Frozen records shared by collection, research, risk and execution."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


Instant = Annotated[AwareDatetime, AfterValidator(as_utc)]
PositivePrice = Annotated[float, Field(gt=0, strict=True)]
Count = Annotated[int, Field(ge=0, strict=True)]


class Model(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, validate_default=True
    )


def fingerprint(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Status(StrEnum):
    UNAVAILABLE = "unavailable"
    STALE = "stale"
    INSUFFICIENT = "insufficient"
    INVALID = "invalid"
    OBSERVED = "observed"


class Action(StrEnum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"
    ABSTAIN = "abstain"


class Quality(Model):
    status: Status
    reasons: tuple[str, ...] = ()


class Bar(Model):
    symbol: str
    start: Instant
    open: PositivePrice
    high: PositivePrice
    low: PositivePrice
    close: PositivePrice
    volume: Count
    revision: str = ""

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("open and close must lie within the bar range")
        return self


class Quote(Model):
    symbol: str
    at: Instant
    bid: PositivePrice
    ask: PositivePrice

    @model_validator(mode="after")
    def check_spread(self) -> Self:
        if self.ask < self.bid:
            raise ValueError("crossed quote")
        return self


class MarketObservation(Model):
    symbol: str
    as_of: Instant
    bars: tuple[Bar, ...]
    quote: Quote | None
    quality: Quality
    source: str = "alpaca"
    feed: str = "iex"
    adjustment: str = "raw"

    @model_validator(mode="after")
    def check_members(self) -> Self:
        if any(bar.symbol != self.symbol for bar in self.bars):
            raise ValueError("mixed market observation symbols")
        if self.quote and self.quote.symbol != self.symbol:
            raise ValueError("quote symbol differs from observation")
        if any(left.start >= right.start for left, right in zip(self.bars, self.bars[1:])):
            raise ValueError("bars must be unique and ordered")
        return self


class NewsEvidence(Model):
    status: Status
    score: Annotated[float, Field(ge=-1, le=1)] | None = None
    unique_count: Count = 0
    newest_at: Instant | None = None
    newest_age_hours: Annotated[float, Field(ge=0)] | None = None
    rejected: Count = 0
    unrelated: Count = 0
    acquisition_failures: Count = 0
    inference_failures: Count = 0
    sources: tuple[str, ...] = ()
    document_ids: tuple[str, ...] = ()
    model_revision: str | None = None
    tokenizer_revision: str | None = None
    extraction_policy: str | None = None
    mean_uncertainty: Annotated[float, Field(ge=0, le=1)] | None = None

    @model_validator(mode="after")
    def check_observed(self) -> Self:
        if self.status == Status.OBSERVED and (
            self.score is None or self.newest_at is None or self.unique_count < 1
        ):
            raise ValueError("observed news requires a score, timestamp and documents")
        return self


class Technical(Model):
    status: Status
    sma: PositivePrice | None = None
    deviation_bps: float | None = None
    direction: Literal["bullish", "bearish", "flat"] | None = None


class FeatureSnapshot(Model):
    snapshot_id: str
    symbol: str
    as_of: Instant
    strategy_version: str
    config_hash: str
    market: MarketObservation
    news: NewsEvidence
    technical: Technical


class Position(Model):
    symbol: str
    quantity: Count = 0
    average_price: Annotated[float, Field(ge=0)] = 0
    opened_at: Instant | None = None

    @model_validator(mode="after")
    def check_cost(self) -> Self:
        if self.quantity and (self.average_price <= 0 or self.opened_at is None):
            raise ValueError("an open position requires fill price and time")
        return self


class Proposal(Model):
    decision_id: str
    snapshot_id: str
    strategy_version: str
    config_hash: str
    symbol: str
    as_of: Instant
    action: Action
    input_position: Position | None = None
    reasons: Annotated[tuple[str, ...], Field(min_length=1)]
