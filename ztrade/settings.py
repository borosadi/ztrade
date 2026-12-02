"""Load a versioned research configuration from package resources or an explicit file."""

from __future__ import annotations

import os
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .contracts import Model, fingerprint

# Curated individual equity allowlist. Paper mode also checks broker asset metadata.
Equity = Literal["TSLA", "PLTR", "NET", "DDOG"]
Fraction = Annotated[float, Field(gt=0, le=1)]
PositiveInt = Annotated[int, Field(gt=0, strict=True)]


class Settings(Model):
    universe: tuple[Equity, ...] = ("TSLA", "PLTR", "NET", "DDOG")
    feed: Literal["iex", "sip"] = "iex"
    bar_minutes: Literal[1, 2, 3, 5, 6, 10, 15, 30] = 15
    lookback_bars: Annotated[int, Field(ge=2, le=1000, strict=True)] = 26
    refresh_overlap_bars: PositiveInt = 3
    max_bar_age_minutes: PositiveInt = 30
    max_quote_age_seconds: PositiveInt = 90
    max_spread_bps: Annotated[float, Field(gt=0, lt=10000)] = 35
    news_lookback_hours: Annotated[float, Field(gt=0, le=744)] = 72
    news_max_age_hours: Annotated[float, Field(gt=0)] = 24
    min_news_count: PositiveInt = 1
    sma_bars: Annotated[int, Field(ge=2, strict=True)] = 20
    technical_confirmation_bps: Annotated[float, Field(ge=0, lt=10000)] = 10
    entry_sentiment: Annotated[float, Field(gt=0, le=1)] = 0.25
    exit_sentiment: Annotated[float, Field(ge=-1, lt=0)] = -0.25
    max_holding_hours: Annotated[float, Field(gt=0)] = 48
    stop_loss_fraction: Annotated[float, Field(gt=0, lt=1)] = 0.03
    take_profit_fraction: Fraction = 0.06
    initial_cash: Annotated[float, Field(gt=0)] = 100000
    risk_per_trade_fraction: Fraction = 0.001
    max_position_fraction: Fraction = 0.05
    max_total_exposure_fraction: Fraction = 0.8
    max_positions: PositiveInt = 3
    daily_loss_fraction: Fraction = 0.02
    max_daily_trades: PositiveInt = 5

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if not self.universe or len(set(self.universe)) != len(self.universe):
            raise ValueError("configure a non-empty universe with unique individual equities")
        if self.news_max_age_hours > self.news_lookback_hours:
            raise ValueError("news lookback must cover allowed freshness")
        if self.lookback_bars < self.sma_bars:
            raise ValueError("lookback_bars must cover sma_bars")
        if self.refresh_overlap_bars > self.lookback_bars:
            raise ValueError("refresh overlap must fit in the lookback")
        if self.max_position_fraction > self.max_total_exposure_fraction:
            raise ValueError("position limit exceeds the portfolio exposure limit")
        return self

    @property
    def config_hash(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


def load_settings(path: Path | str | None = None) -> Settings:
    location = path if path is not None else os.environ.get("ZTRADE_CONFIG")
    if location is None:
        config = files("ztrade").joinpath("baseline.toml")
    else:
        config = Path(location).expanduser()
        if path is None and not config.is_absolute():
            raise ValueError("ZTRADE_CONFIG must be an absolute path")
    with config.open("rb") as stream:
        return Settings.model_validate(tomllib.load(stream))
