"""Point-in-time replay of an offline recording using the production tables and identities."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from ztrade.calendar import completed_starts
from ztrade.contracts import Bar, Quote
from ztrade.market_data import refresh_market
from ztrade.replay import replay_recording
from ztrade.sentiment import FinBERTAnalyzer, NewsDocument, ingest_news
from ztrade.settings import Settings
from ztrade.storage import database, migrate


def test_recording_preserves_first_decision_after_bar_and_story_corrections(tmp_path, monkeypatch):
    settings = Settings(lookback_bars=4, sma_bars=4)
    first = datetime(2025, 3, 10, 15, 0, tzinfo=UTC)
    revised = first + timedelta(seconds=20)
    starts = completed_starts(first, 15, 4)
    recording = tmp_path / "input.sqlite"
    provider = Mock()

    def acquire(conn, at, closes, headline):
        provider.quote.return_value = Quote(symbol="TSLA", at=at, bid=101.99, ask=102)
        provider.bars.side_effect = lambda symbol, start, *_: [
            Bar(symbol=symbol, start=t, low=95, high=105, open=100, close=c, volume=20)
            for t, c in zip(starts, closes, strict=True)
            if t >= start
        ]
        # Exercise the actual model identity path with a test double for inference.
        classifier = FinBERTAnalyzer()
        classifier.analyze = Mock(
            return_value={
                "positive": float(headline == "rise"),
                "negative": float(headline == "fall"),
                "neutral": 0.0,
            }
        )
        doc = NewsDocument(
            provider_id="100",
            source="fixture",
            symbols=("TSLA",),
            published_at=first,
            updated_at=at,
            headline=headline,
        )
        ingest_news(conn, "TSLA", [doc], at, classifier)
        refresh_market(conn, settings, "TSLA", at, provider, clock=lambda: at)
        classifier.analyze.assert_called_once()

    def no_inference(*args, **kwargs):
        pytest.fail("recorded replay must never classify live text")

    monkeypatch.setattr(FinBERTAnalyzer, "analyze", no_inference)
    with database(recording, create=True) as conn:
        migrate(conn)
        acquire(conn, first, [97, 98, 100, 102], "rise")
    before = replay_recording(settings, recording, "TSLA", first, revised)
    assert before["cycles"][0]["proposal"]["action"] == "buy"
    assert before["cycles"][0]["risk"]["approved"]
    with database(recording) as conn:
        acquire(conn, revised, [97, 98, 100, 96], "fall")
    full = replay_recording(settings, recording, "TSLA", first, revised + timedelta(seconds=1))
    assert full["cycles"][0] == before["cycles"][0]
    assert full["cycles"][1]["proposal"]["action"] == "sell"
    assert full["cycles"][1]["risk"]["approved"]
    assert full["cycles"][1]["news"]["unique_count"] == 1
    assert full["cycles"][1]["news"]["score"] == -1
    assert full["cycles"][0]["news"]["document_ids"] != full["cycles"][1]["news"]["document_ids"]
    assert replay_recording(settings, recording, "TSLA", first, revised) == before
    with pytest.raises(ValueError, match="No recorded"):
        replay_recording(settings, recording, "PLTR", first, revised)
