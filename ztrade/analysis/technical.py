"""Price versus SMA momentum on completed regular-session bars."""

from datetime import timedelta
from math import fsum

from ztrade.contracts import MarketObservation, Status, Technical
from ztrade.settings import Settings


class TechnicalAnalyzer:
    def analyze(self, market: MarketObservation, settings: Settings) -> Technical:
        if market.quality.status != Status.OBSERVED:
            return Technical(status=market.quality.status)
        if len(market.bars) < settings.lookback_bars:
            return Technical(status=Status.INSUFFICIENT)

        end = market.bars[-1].start + timedelta(minutes=settings.bar_minutes)
        age = market.as_of - end
        if age < timedelta(0):
            return Technical(status=Status.INVALID)
        if age > timedelta(minutes=settings.max_bar_age_minutes):
            return Technical(status=Status.STALE)

        closes = [b.close for b in market.bars[-settings.sma_bars :]]
        if min(closes) == max(closes):
            return Technical(
                status=Status.OBSERVED, sma=closes[-1], deviation_bps=0, direction="flat"
            )
        sma = fsum(closes) / len(closes)
        deviation = 10000 * (closes[-1] - sma) / sma
        direction = "flat"
        if deviation > settings.technical_confirmation_bps:
            direction = "bullish"
        elif deviation < -settings.technical_confirmation_bps:
            direction = "bearish"
        return Technical(
            status=Status.OBSERVED, sma=sma, deviation_bps=deviation, direction=direction
        )
