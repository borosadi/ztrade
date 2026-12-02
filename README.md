# Ztrade

Ztrade runs a deterministic long/flat research strategy for individual US stocks. TSLA is the first integration case. The default universe also includes PLTR, NET and DDOG. The synthetic demonstration verifies the software lifecycle. These symbols and thresholds have no established return or sentiment edge.

## Offline quick start

Install uv and Python 3.11 or 3.12. From the repository root run:

```sh
uv sync --locked
uv run ztrade doctor
uv run ztrade demo
uv run ztrade replay --db /tmp/tsla-replay.sqlite
```

Demo needs no credentials, network, model download or services after installation. Replay creates a **new** SQLite file when given an output path. Choose an unused name for another run. The bundled tape contains invented prices, quotes and news. A labeled fixture classifier supplies synthetic probabilities. Each event reveals only its completed bars and news versions. The default tape buys TSLA, holds, closes the position, then proposes another buy that risk rejects on spread. A submitted order first appears pending. Partial and final confirmations book the fills. Read `cycles[].proposal`, `risk`, `broker_updates` and `account` in the JSON output.

The simulator assumes immediate liquidity for the approved quantity at the tick-rounded ask for buys and bid for sells. It splits orders of two or more shares into two fills at the event timestamp. Trading cost is the spread, with zero additional slippage, fees and latency. Final cash and realized P&L describe that particular tape.

## Data and decisions

1. Request completed raw Alpaca bars and a timestamped quote from the configured feed. Overlap the ingestion watermark to catch revisions. Validate the regular-session grid, warmup, freshness and prices.
2. Acquire paginated Alpaca News. Save document versions, provider IDs, URLs, publisher, issuer links, publication/update/observation times and content hashes. Classify the headline and summary using pinned FinBERT weights and tokenizer. The extraction policy takes the first 512 wordpieces. Errors persist as failures. A successful neutral classification retains its probabilities.
3. Freeze the market observation, technical feature and news coverage in a snapshot. The strategy proposes a buy when relevant, sufficiently fresh positive evidence meets the configured threshold and the completed close exceeds its SMA confirmation band. Score is the equal-weight mean of positive minus negative class probability across eligible unique documents. Confidence describes text classification. It does not estimate trade returns.
4. Serialize account authorization and reservation in SQLite. A buy requires a fresh, reconciled account, an eligible asset, an executable quote, sufficient evidence and available portfolio capacity. Risk sizes in whole shares from equity, stop distance, buying power, cash and exposure limits. HOLD and abstention retain their reasons and input references.
5. Save the client order ID before dispatch. Submit a regular-session DAY limit order and book only confirmed cumulative fill deltas. Reconcile outstanding orders, cash and quantities against the broker. Follow a fill through `stock_fills → stock_intents → stock_decisions → stock_snapshots`.

The calendar uses America/New_York exchange sessions, including holidays and early closes. Storage uses UTC. Daily entry counts include reserved buys that later expire or are canceled. Daily realized P&L uses weighted-average cost and the authorizing DAY order’s New York session date, including for later confirmations. A delayed cumulative broker report can combine multiple underlying fills. Entry limits use realized losses against starting account capital. [Parameters and risk formulas](docs/parameters.md) · [Market data and revision policy](docs/market-data.md) · [News policy and model smoke check](docs/news.md) · [Ledger and trace query](docs/ledger.md)

## Configure and bootstrap

Use a dedicated, initially flat **USD Alpaca paper account** with positive cash and no open orders. Only one application ledger should control that account. Use a local disk or a shared Docker volume on one host. The paper extra includes CPU PyTorch on Linux. Data access needs Alpaca credentials and feed entitlement. FinBERT needs its pinned Hugging Face checkpoint locally or network access to fetch it on first inference.

```sh
uv sync --locked --extra paper
cp .env.example .env
# Populate .env with paper credentials and ALPACA_PAPER_ACCOUNT_ID (the account UUID).
set -a
. ./.env
set +a
export ZTRADE_DB="$PWD/data/paper.sqlite"
uv run --extra paper ztrade migrate --db "$ZTRADE_DB"
uv run --extra paper ztrade doctor --db "$ZTRADE_DB"
cp ztrade/baseline.toml /tmp/ztrade-research.toml
export ZTRADE_CONFIG=/tmp/ztrade-research.toml
```

The defaults are package resources. Pass `--config PATH` after a command or set the absolute `ZTRADE_CONFIG` path. Use a TSLA-only universe for the first paper smoke run. Additional supported symbols can be enabled after that. The default feed is IEX. Choosing SIP makes explicit SIP requests and requires access for both historical bars and current quotes.

Backfill accepts aware timestamps and at most 31 days per request. Select a recent window covering the configured lookback. This example uses fixed historical boundaries:

```sh
uv run --extra paper ztrade backfill --symbol TSLA \
  --start 2025-06-02T13:30:00Z --end 2025-06-03T20:00:00Z
uv run --extra paper ztrade coverage
```

Backfill timestamps newly acquired bar corrections and news at observation time. Running it today cannot reconstruct what the application knew in 2025. The live collector bootstraps its own required warmup. Coverage reports each configured stock's unique usable documents, newest usable publication time, sources, rejected/unrelated items, and acquisition/inference failures. Exact duplicate headlines or equivalent canonical URLs collapse syndicated copies. Coverage may be sparse for an individual IEX symbol or publisher.

## Controlled paper validation

Keep scheduled runs paused. Verify the account UUID against the Alpaca paper console and confirm the paper base URL in `.env`. During a regular session:

```sh
uv run --extra paper ztrade reconcile --mode paper
uv run --extra paper ztrade run-once --mode paper --symbol TSLA
uv run --extra paper ztrade reconcile --mode paper
```

Inspect data statuses, proposal reason, spread, risk result and client order ID. A hold, rejection or abstention is a valid cycle. To validate an actual order, wait for an eligible proposal, then match its client ID, side, limit, quantity, partial/final fills, cash and holdings in Alpaca's paper console and the ledger. Reconcile again after broker updates and after an application restart. Verify a later exit and flat holdings. To cancel a pending intent:

```sh
uv run --extra paper ztrade cancel --mode paper --client-order-id CLIENT_ORDER_ID
uv run --extra paper ztrade reconcile --mode paper
```

A lost submission response leaves the intent reserved against capacity. Reconciliation queries the stable client ID. An ambiguous dispatch with no visible broker record requires investigation with Alpaca. A definitive refusal releases capacity. Unexpected cash, holdings, external orders, corporate actions or a corrected historical fill can halt entries. Compare account activity and the frozen decision before changing any state. A new account or account reset needs a separate ledger.

**Protection runs in the application.** Each regular-session cycle evaluates the executable bid against the stop and target derived from average booked cost, plus time and reversal exits. Check `account.protection`, the latest proposal, any pending sell and confirmed holdings. Preserve configured coverage for every open position. Entry loss/count limits allow risk reduction. A scheduled check can miss an intrabar crossing, an outage or an overnight gap. A DAY limit can expire unfilled. Keep observing the paper account during a pause or outage.

## Recorded replay

Save paper run observations in the application ledger. Replay reads a consistent, read-only view of stored acquisition instants for one symbol. It evaluates the selected strategy settings with the bar revisions and document classifications available at each instant. Feed and interval must match the recording. The simulated account starts flat with configured initial cash. Choose boundaries that contain recorded cycles:

```sh
uv run ztrade replay --recording "$ZTRADE_DB" --symbol TSLA \
  --start 2025-06-02T13:30:00Z --end 2025-06-03T20:00:00Z \
  --db /tmp/recorded-run.sqlite
```

A backfill alone has no historical decision-time quotes. For a synthetic tape use `ztrade replay --fixture PATH`; see the [bundled TSLA tape](ztrade/fixtures/tsla.json).

## Deployment, tests and troubleshooting

```sh
uv sync --locked --extra airflow
uv run --no-sync pytest --cov=ztrade
uv build --wheel
./airflow/start-airflow.sh
```

Airflow runs the same application cycle as the CLI. Demo is manual. Explicit paper mode enables scheduled regular-session cycles and periodic account reconciliation. The application and Airflow metadata have separate migration services. [Airflow setup and commands](airflow/README.md)

- **Missing ledger** — Run `ztrade migrate --db PATH` and use the same path for subsequent commands. Migrations are additive and rerunnable. Historical tables, JSON state and original SQL migrations stay available. The baseline reads only its own tables. Archived setup and previous agent configurations live under `.archive/pre-baseline/`.
- **No eligible entry** — Inspect `market.reasons`, news status/count/freshness and proposal reasons. A missing interval, an old quote, a model error or an unavailable source can legitimately block a buy. Check credentials, data entitlement and model cache if acquisition or inference failed.
- **Unmatched account** — Inspect `reconciliation_reason`, pending IDs and Alpaca activity. Pause new cycles before investigating a divergence. Keep the original database and backups. Reconcile normal late fills and cancellations.
- **Closed session** — Paper cycles skip, including market holidays. Immediately after the open the previous session's completed bar may be stale.
- **Installation** — Use the locked Python environment. When the paper extra is needed, include `--extra paper` with uv commands, or use `--no-sync` after syncing that extra.

[Implementation checklist and verification](IMPLEMENTATION.md) · [Architecture decision](docs/adr/ADR-011-stocks-only-baseline.md)
