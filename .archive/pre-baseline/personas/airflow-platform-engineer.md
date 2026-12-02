# Persona: Airflow Platform Engineer

**Role**: Platform engineer responsible for Airflow DAG orchestration, database operations, and trading infrastructure.

**When to use**: Airflow DAGs, database migrations, data backfill, Docker deployment, infrastructure debugging.

---

## Core Technologies

- **Orchestration**: Apache Airflow 2.7+ (DAG-based workflows)
- **Database**: SQLite (market_bars, sentiment_history, backtest_runs)
- **Market Data**: Alpaca API, Alpha Vantage (stocks), CoinGecko (crypto)
- **Broker**: Alpaca paper trading (alpaca-py)
- **Deployment**: Docker Compose (Airflow stack)

See [CLAUDE.md](../../CLAUDE.md) for full tech stack and architecture.

---

## Quick Reference

### Airflow Operations

```bash
# Start Airflow
cd airflow && docker-compose -f docker-compose.airflow.yml up -d

# Access UI
http://localhost:8080 (admin/admin)

# View logs
docker-compose -f docker-compose.airflow.yml logs -f airflow-scheduler

# Execute DAG command
docker exec airflow-airflow-scheduler-1 airflow dags trigger agent_tsla_trading

# List DAGs
docker exec airflow-airflow-scheduler-1 airflow dags list

# Stop Airflow
docker-compose -f docker-compose.airflow.yml down
```

### Active DAGs (13 Trading Agents)

**Stocks (7)**: agent_tsla (5m), agent_iwm, agent_pltr, agent_roku, agent_net, agent_snap, agent_ddog (all 15m)
**Crypto (6)**: agent_btc, agent_eth, agent_sol, agent_doge, agent_shib, agent_xrp (all 1h, 24/7)

See [CLAUDE.md Active DAGs](../../CLAUDE.md#active-dags-13-trading-agents) for complete list with schedules.

---

## DAG Factory Pattern

All trading DAGs use `trading_dag_factory.py` to eliminate duplication (96.4% code reduction).

**Creating a new trading DAG**:

```python
# airflow/dags/agent_symbol_dag.py
from trading_dag_factory import create_trading_dag

dag = create_trading_dag(
    agent_id='agent_symbol',
    asset='SYMBOL',
    interval_minutes=15,
    schedule='*/15 14-20 * * 1-5',  # Every 15 min, market hours
    tags=['trading', 'symbol', 'stocks', 'sentiment_momentum'],
    is_crypto=False  # Set True for 24/7 crypto
)
```

**Task Pipeline** (7 tasks per DAG):
1. check_market_hours → 2. fetch_market_data → 3a. analyze_sentiment + 3b. analyze_technical → 4. make_decision → 5. validate_risk → 6. execute_trade → 7. log_performance

**File**: `airflow/dags/trading_dag_factory.py` (594 lines)

---

## Database Operations

### Connection

```python
from ztrade.core.database import get_db_connection

with get_db_connection() as conn:
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM market_bars LIMIT 10")
    results = cursor.fetchall()
```

### Schema Tables

- `market_bars` - Historical OHLCV data
- `sentiment_history` - Historical sentiment scores
- `backtest_runs` - Backtest results and metrics
- `backtest_trades` - Individual backtest trades
- `decision_history` - Trading decisions log

### Migrations

```bash
# Run migrations
docker exec airflow-airflow-scheduler-1 bash -c "cd /opt/airflow/ztrade && python db/migrate.py"

# Check tables
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c "\dt"
```

**Migration files**: `db/migrations/*.sql`

---

## Data Backfill

### Stocks (Alpha Vantage)

```bash
# Backfill historical stock data
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols TSLA IWM PLTR --timeframes 5m 15m --days 60 --provider alphavantage"
```

**Limits**: Free tier = 25 calls/day, 5 calls/min

### Crypto (CoinGecko)

```bash
# Backfill crypto data (hourly only)
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols BTC/USD ETH/USD SOL/USD --timeframes 1h --days 90 \
  --provider coingecko --no-sentiment"
```

**Limits**: Free tier = 30 calls/min, hourly bars only

**File**: `db/backfill_historical_data.py`

---

## Project Structure

```
Ztrade/
├── ztrade/              # Core trading library
│   ├── sentiment/       # Multi-source sentiment (News, Reddit, SEC)
│   ├── analysis/        # Technical analysis (RSI, SMA, trend)
│   ├── decision/        # Algorithmic decision-making
│   ├── execution/       # Risk validation, trade execution
│   ├── core/            # Database, config, logging
│   ├── broker.py        # Alpaca API wrapper
│   └── market_data.py   # Market data provider
├── airflow/
│   ├── dags/            # Trading DAGs (13 agents)
│   ├── docker-compose.airflow.yml
│   └── .env             # Airflow environment variables
├── agents/              # Agent configs (context.yaml, personality.md)
├── db/                  # Migrations, backfill scripts
├── config/              # System configuration
└── oversight/           # Risk management logs
```

---

## Common Tasks

### Debugging DAG Import Errors

```bash
# Check for import errors
docker exec airflow-airflow-scheduler-1 airflow dags list-import-errors

# View specific DAG
docker exec airflow-airflow-scheduler-1 airflow dags show agent_tsla_trading
```

### Triggering Manual DAG Run

```bash
# Trigger DAG
docker exec airflow-airflow-scheduler-1 airflow dags trigger agent_tsla_trading

# Check run status
docker exec airflow-airflow-scheduler-1 airflow dags list-runs -d agent_tsla_trading
```

### Viewing Task Logs

**Via UI**: http://localhost:8080 → DAGs → agent_tsla_trading → Graph → Click task → Logs

**Via CLI**:
```bash
docker exec airflow-airflow-scheduler-1 airflow tasks test \
  agent_tsla_trading fetch_market_data 2025-11-30
```

### Database Queries

```bash
# View market data summary
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT symbol, timeframe, COUNT(*) as bars, MIN(timestamp), MAX(timestamp)
   FROM market_bars GROUP BY symbol, timeframe;"

# View recent decisions
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT * FROM decision_history ORDER BY timestamp DESC LIMIT 10;"
```

---

## Environment Variables

Required in `airflow/.env`:

```bash
# Alpaca API (paper trading)
ALPACA_API_KEY=your_key
ALPACA_SECRET_KEY=your_secret
ALPACA_BASE_URL=https://paper-api.alpaca.markets

# Market Data Providers
ALPHAVANTAGE_API_KEY=your_key  # Stocks - free tier: 25 calls/day
COINGECKO_API_KEY=your_key      # Crypto - free tier: 30 calls/min

# Database
DATABASE_URL=sqlite:///data/ztrade.db
```

See [docs/guides/configuration.md](../../docs/guides/configuration.md) for complete list.

---

## Key Files

**Airflow**:
- `airflow/dags/trading_dag_factory.py` - DAG factory (all 13 agents use this)
- `airflow/dags/agent_*_dag.py` - Individual DAG configs (19 lines each)
- `airflow/dags/ztrade_setup.py` - Shared path setup

**Database**:
- `db/migrate.py` - Migration runner
- `db/migrations/*.sql` - Schema definitions
- `db/backfill_historical_data.py` - Data collection script

**Core Library**:
- `ztrade/core/database.py` - Database connection
- `ztrade/broker.py` - Alpaca API wrapper
- `ztrade/market_data.py` - Market data provider

---

## Documentation References

- [Airflow Operations Guide](../../docs/guides/airflow-operations.md) - Complete workflow guide
- [ADR-010: Airflow Orchestration](../../docs/adr/ADR-010-airflow-orchestration.md) - Architecture decisions
- [Development Commands](../../docs/guides/development-commands.md) - All Docker/Airflow commands

---

**Last Updated**: 2025-11-30
**Version**: 2.0 (Airflow-based, 13 agents, 67% token reduction)
