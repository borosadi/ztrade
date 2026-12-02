import pytest
from pydantic import ValidationError

from ztrade.settings import Settings, load_settings


def test_default_resource_is_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert load_settings() == Settings()
    assert Settings().config_hash == load_settings().config_hash


def test_custom_configuration(tmp_path, monkeypatch):
    config = tmp_path / "tuned.toml"
    config.write_text('universe = ["NET"]\nentry_sentiment = 0.8\n')
    monkeypatch.setenv("ZTRADE_CONFIG", str(config))
    assert load_settings().universe == ("NET",)
    assert load_settings().config_hash != Settings().config_hash
    monkeypatch.setenv("ZTRADE_CONFIG", "tuned.toml")
    with pytest.raises(ValueError, match="absolute path"):
        load_settings()


@pytest.mark.parametrize(
    "overrides",
    [
        {"universe": ["BTC/USD"]},
        {"universe": ["IWM"]},
        {"universe": ["TSLA"] * 2},
        {"universe": []},
        {"mode": "live"},
        {"lookback_bars": 10},
        {"risk_per_trade_fraction": float("nan")},
        {"max_quote_age_seconds": 0},
        {"max_position_fraction": 1, "max_total_exposure_fraction": 0.2},
    ],
)
def test_invalid_configuration(overrides):
    with pytest.raises(ValidationError):
        Settings(**overrides)
