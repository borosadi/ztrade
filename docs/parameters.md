# Research parameters

The installed wheel includes `ztrade/baseline.toml`. Copy it to a file you control, then pass `--config /absolute/path/to/research.toml` after the CLI command or set `ZTRADE_CONFIG` to that absolute path. Airflow reads the same configuration. Omitted keys use the packaged defaults. Unknown keys and incompatible limits fail validation. The configuration hash covers every resolved parameter, including defaults.

## Collection and data quality

| Key | Default | Meaning |
| --- | --- | --- |
| `universe` | TSLA, PLTR, NET, DDOG | Select a nonempty subset of these individual US stocks. Paper runs also check the broker's asset metadata. |
| `feed` | iex | Requested Alpaca feed for bars and quotes. A configured SIP feed requires the corresponding entitlement. |
| `bar_minutes` | 15 | Minutes per regular-session bar. Supported values are 1, 2, 3, 5, 6, 10, 15 and 30. |
| `lookback_bars` | 26 | Required consecutive completed bars. Must cover the SMA window. |
| `refresh_overlap_bars` | 3 | Revisit this many previously ingested bars to check for revisions. |
| `max_bar_age_minutes` | 30 | Maximum elapsed minutes since the last completed bar ended. Opening cycles may wait for fresh history. |
| `max_quote_age_seconds` | 90 | Maximum age of a bid/ask quote at decision and authorization. |
| `max_spread_bps` | 35 | Maximum entry spread as basis points of the quote midpoint. |
| `news_lookback_hours` | 72 | Window searched for evidence and coverage diagnostics. |
| `news_max_age_hours` | 24 | Maximum age of qualifying news. Must fit inside the lookback. |
| `min_news_count` | 1 | Minimum number of unique, relevant, usable documents. |

## Strategy

| Key | Default | Meaning |
| --- | --- | --- |
| `sma_bars` | 20 | Number of completed closes in the arithmetic moving average, including the latest close. |
| `technical_confirmation_bps` | 10 | Close above the SMA by more than this band gives bullish confirmation. Close below by more than the band gives a bearish exit. |
| `entry_sentiment` | 0.25 | Enter when the observed news score reaches this value and price confirms. |
| `exit_sentiment` | -0.25 | Exit when the observed news score falls to or below this value. |
| `max_holding_hours` | 48 | Wall-clock time since opening fill, including nights and weekends. Evaluated during regular sessions. |
| `stop_loss_fraction` | 0.03 | Trigger a protective sale when a fresh bid reaches or crosses the stop below average fill cost. Also determines risk-budget sizing. |
| `take_profit_fraction` | 0.06 | Trigger a sale when a fresh bid reaches or crosses this gain over average fill cost. |

A held position can exit on any one of the price, time, technical or sentiment conditions. A protective sale still needs a tradable session and a fresh executable quote. The application evaluates these conditions when its cycle runs. Scheduler outages, overnight moves, wide spreads, pending orders and unfilled sell limits can leave a position open beyond its threshold. Inspect the per-cycle proposal, risk result, broker order status and reconciled holdings to verify a protective exit.

## Account and sizing

| Key | Default | Meaning |
| --- | --- | --- |
| `initial_cash` | 100000 | Starting simulated cash. Paper mode initializes from the dedicated broker account. |
| `risk_per_trade_fraction` | 0.001 | Entry risk budget as a fraction of equity, before other caps. |
| `max_position_fraction` | 0.05 | Maximum equity fraction committed to one stock. |
| `max_total_exposure_fraction` | 0.80 | Aggregate cap on marked/committed long exposure including reservations. |
| `max_positions` | 3 | Maximum concurrently held or reserved symbols. |
| `daily_loss_fraction` | 0.02 | Halt new entries at the realized loss threshold relative to the account's initial cash balance. |
| `max_daily_trades` | 5 | Maximum authorized buy intents per account per exchange-session date. Canceled or rejected intents consume their slot. |

Sizing divides the equity risk budget by the stop fraction to obtain a notional budget. The ledger caps the result by available cash, buying power, per-position and remaining total exposure, and rounds down to whole shares at the buy limit. Daily realized P&L uses confirmed sale proceeds less the sold shares’ weighted-average cost. The trading day follows America/New_York. Research scores and classifier probabilities do not enter the size calculation.
