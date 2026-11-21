import json
import sqlite3
from datetime import datetime, timezone
from importlib.resources import files

import pytest

from ztrade import app
from ztrade.replay import replay
from ztrade.settings import load_settings
from ztrade.storage import database, migrate


def test_replay_lifecycle_and_reproduction(tmp_path):
    settings = load_settings()
    paths = [tmp_path / "first.sqlite", tmp_path / "second.sqlite"]
    first, second = [replay(settings, db=path) for path in paths]
    assert first == second
    cycles = first["cycles"]
    assert [row["proposal"]["action"] for row in cycles] == ["buy", "hold", "sell", "buy"]
    assert [row["risk"]["approved"] for row in cycles] == [True, False, True, False]
    assert "spread" in cycles[-1]["risk"]["reason"]
    assert [ev["status"] for ev in cycles[0]["broker_updates"]] == ["pending", "partial", "filled"]
    assert cycles[0]["account"]["positions"]["TSLA"]["quantity"] > 0
    assert first["account"]["reconciled"]
    assert first["account"]["positions"] == {}
    assert first["account"]["fill_count"] == 4
    with sqlite3.connect(paths[0]) as a, sqlite3.connect(paths[1]) as b:
        assert list(a.iterdump()) == list(b.iterdump())
        assert a.execute("PRAGMA foreign_key_check").fetchall() == []
        assert a.execute("""
            SELECT count(*) FROM stock_fills f JOIN stock_intents i USING(client_order_id)
            JOIN stock_decisions d USING(decision_id) JOIN stock_snapshots s USING(snapshot_id)
        """).fetchone() == (4,)
    with pytest.raises(FileExistsError):
        replay(settings, db=paths[0])


def test_future_news_and_bars_do_not_change_earlier_decisions(tmp_path):
    tape = json.loads(files("ztrade").joinpath("fixtures/tsla.json").read_text())
    original = replay(load_settings())
    tape["events"][-1]["news"]["headline"] = tape["events"][0]["news"]["headline"]
    tape["events"][-1]["news"]["label"] = "negative"
    tape["initial_bars"][-1]["high"] *= 2
    edited = tmp_path / "later-revision.json"
    edited.write_text(json.dumps(tape))
    assert replay(load_settings(), edited)["cycles"][:3] == original["cycles"][:3]


def test_modes_and_holiday_skip_before_network(tmp_path, monkeypatch):
    def forbidden():
        pytest.fail("attempted a broker call")

    monkeypatch.setattr(app.PaperBroker, "from_env", forbidden)
    monkeypatch.setattr(app, "utc_now", lambda: datetime(2025, 7, 4, 15, tzinfo=timezone.utc))
    args = load_settings(), tmp_path / "missing.sqlite"
    assert app.run_once(*args, mode="paper")["status"] == "closed"
    assert app.run_once(*args)["source"] == "synthetic"
    with pytest.raises(ValueError):
        app.run_once(*args, mode="live")


def test_migration_preserves_historical_data(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE market_bars (legacy_symbol TEXT)")
        conn.execute("INSERT INTO market_bars VALUES ('historic-row')")
    with database(path, create=True) as conn:
        migrate(conn)
        migrate(conn)
        assert conn.execute("SELECT * FROM market_bars").fetchall() == [("historic-row",)]
        assert conn.execute("SELECT count(*) FROM baseline_bar").fetchone() == (0,)


def test_cli_backfill_acquires_bars_and_news_and_reports_partial_failure(
    tmp_path, monkeypatch, capsys
):
    import sys
    from unittest.mock import Mock

    from ztrade import cli
    from ztrade.contracts import Bar, Status
    from ztrade.sentiment import NewsDocument, ingest_news

    at = datetime(2025, 6, 3, 14, 0, tzinfo=timezone.utc)
    start = at.replace(hour=13, minute=45)
    path = tmp_path / "bootstrap.sqlite"
    with database(path, create=True) as conn:
        migrate(conn)
    provider = Mock()
    provider.bars.return_value = [
        Bar(symbol="TSLA", start=start, open=10, close=11, high=12, low=9, volume=5)
    ]
    monkeypatch.setattr(app, "market_client", lambda: provider)
    monkeypatch.setattr(app, "utc_now", lambda: at)
    doc = NewsDocument(
        provider_id="1",
        source="test",
        symbols=["TSLA"],
        headline="Test filing",
        published_at=start,
        updated_at=start,
    )
    monkeypatch.setattr(
        app.FinBERTAnalyzer,
        "analyze",
        lambda self, text: dict(positive=0.2, negative=0.1, neutral=0.7),
    )

    def fetch(conn, symbol, window_start, end, classifier):
        assert window_start == start and end == at
        return ingest_news(conn, symbol, [doc], at, classifier)

    monkeypatch.setattr(app, "acquire_news", fetch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "ztrade",
            "backfill",
            "--db",
            str(path),
            "--symbol",
            "TSLA",
            "--start",
            start.isoformat(),
            "--end",
            at.isoformat(),
        ],
    )
    assert cli.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["bars"]["inserted"] == 1 and result["current_news"]["unique_count"] == 1
    monkeypatch.setattr(app, "acquire_news", lambda *args: Status.UNAVAILABLE)
    assert cli.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["bars"]["unchanged"] == 1 and result["news_acquisition"] == "unavailable"
