# CLAUDE.md

Quick-reference guidance for Claude Code when working with this repository.

---

## 🎯 Context Optimization: Persona System

**IMPORTANT**: For focused development, **use a specialized persona file** instead of this full document.

| Your Task | Use This Persona |
|-----------|------------------|
| Airflow/DAGs/Database/Docker/Infrastructure | [Airflow Platform Engineer](.claude/personas/airflow-platform-engineer.md) |
| Agents/Strategies/Sentiment/Technical Analysis | [Agent Specialist](.claude/personas/agent-specialist.md) |
| Backtesting/Risk/Data Analysis/Performance | [Risk & Data Analyst](.claude/personas/risk-data-analyst.md) |
| Cross-cutting concerns or initial orientation | This file (CLAUDE.md) |

**Benefits**: 60% token reduction, 4x more interactions per session. See [.claude/personas/README.md](.claude/personas/README.md) for full guide.

---

## Project Overview

**Ztrade** is an AI-powered autonomous trading system where multiple AI agents trade different assets independently using sentiment-driven strategies.

**Key Technologies**:
- **Orchestration**: Apache Airflow (DAG-based workflows)
- **Decision-Making**: Algorithmic (60% sentiment + 40% technical analysis)
- **Broker**: Alpaca API (paper trading)
- **Market Data**: Alpaca API, Alpha Vantage (stocks), CoinGecko (crypto)
- **Database**: SQLite (market_bars, sentiment_history, backtest_runs)
- **Deployment**: Docker Compose (Airflow stack)
- **Language**: Python 3.10+

---

## Current System Status (Updated 2025-11-30)

### Active Trading Agents (13)

**Stock Agents (7)** - Market hours (Mon-Fri, 9:30 AM - 4:00 PM EST)

| Agent | Asset | Timeframe | Strategy | Status | Notes |
|-------|-------|-----------|----------|--------|-------|
| agent_tsla | TSLA | 5m | Sentiment-Momentum | ✅ Validated | 91.2% win rate in backtest |
| agent_iwm | IWM | 15m | Sentiment-Momentum | 🆕 Ready | Small-cap sentiment edge (20-30%) |
| agent_pltr | PLTR | 15m | Sentiment-Momentum | 🆕 Ready | AI/defense narratives |
| agent_roku | ROKU | 15m | Sentiment-Momentum | 🆕 Ready | Streaming sector volatility |
| agent_net | NET | 15m | Sentiment-Momentum | 🆕 Ready | Cloud/security narratives |
| agent_snap | SNAP | 15m | Sentiment-Momentum | 🆕 Ready | Social media sentiment |
| agent_ddog | DDOG | 15m | Sentiment-Momentum | 🆕 Ready | DevOps/observability |

**Crypto Agents (6)** - 24/7 trading

| Agent | Asset | Timeframe | Strategy | Status | Notes |
|-------|-------|-----------|----------|--------|-------|
| agent_btc | BTC/USD | 1h | Sentiment-Momentum | 🆕 Ready | 40-60% sentiment alpha |
| agent_eth | ETH/USD | 1h | Sentiment-Momentum | 🆕 Ready | DeFi ecosystem |
| agent_sol | SOL/USD | 1h | Sentiment-Momentum | 🆕 Ready | NFT/ecosystem |
| agent_doge | DOGE/USD | 1h | Sentiment-Momentum | 🆕 Ready | Meme coin, Elon tweets |
| agent_shib | SHIB/USD | 1h | Sentiment-Momentum | 🆕 Ready | Meme coin, Shib Army |
| agent_xrp | XRP/USD | 1h | Sentiment-Momentum | 🆕 Ready | Regulatory/SEC sentiment |

**Archived**: agent_spy (SPY - no sentiment edge), agent_aapl (AAPL - limited edge)

**Portfolio Strategy**: Focus on sentiment-driven volatility in mid-cap stocks and crypto. Avoid HFT-dominated mega-caps.

### System Capabilities

**✅ Working**:
- Apache Airflow orchestration (DAG-based workflows, 13 trading DAGs)
- Real-time market data (Alpaca API)
- Multi-source sentiment analysis (News 40% + Reddit 25% + SEC 25% via FinBERT)
- Traditional technical analysis (RSI, SMA, trend, volume, support/resistance)
- Algorithmic decision-making (60% sentiment + 40% technical)
- Risk validation and circuit breakers
- Paper trading execution (Alpaca)
- Historical data collection (SQLite)
- Backtesting framework (event-driven portfolio simulation, validated on TSLA)
- Full Docker containerization

**📋 Strategic Initiatives**: Validate all 13 agents through backtesting, multi-agent monitoring, risk correlation analysis, performance comparison across asset classes.

---

## Quick Start

### Airflow Operations

```bash
# Start Airflow
cd airflow && docker-compose -f docker-compose.airflow.yml up -d

# Airflow UI: http://localhost:8080 (admin/admin)

# List DAGs
docker exec airflow-airflow-scheduler-1 airflow dags list

# Trigger DAG
docker exec airflow-airflow-scheduler-1 airflow dags trigger agent_tsla_trading

# View logs
docker-compose -f docker-compose.airflow.yml logs -f airflow-scheduler

# Stop Airflow
docker-compose -f docker-compose.airflow.yml down
```

See [docs/guides/airflow-operations.md](docs/guides/airflow-operations.md) for complete operations guide.

### Database Operations

```bash
# Run migrations
docker exec airflow-airflow-scheduler-1 bash -c "cd /opt/airflow/ztrade && python db/migrate.py"

# View market data
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT symbol, timeframe, COUNT(*) FROM market_bars GROUP BY symbol, timeframe;"

# Backfill stocks (Alpha Vantage)
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols TSLA IWM --timeframes 5m 15m --days 60 --provider alphavantage"

# Backfill crypto (CoinGecko)
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols BTC/USD ETH/USD --timeframes 1h --days 90 --provider coingecko --no-sentiment"
```

### Backtesting

```bash
# Run backtest (direct script execution)
uv run python -m ztrade.backtesting.engine --agent agent_tsla --start 2024-01-01 --end 2024-12-31 --save
```

**Note**: CLI commands archived. Use direct script execution or create Airflow DAGs for backtesting workflows.

---

## Documentation Index

**📋 Key Architecture Decisions**:
- [ADR-001](docs/adr/ADR-001-asset-based-architecture.md) - Asset-based agent architecture
- [ADR-002](docs/adr/ADR-002-multi-source-sentiment.md) - Multi-source sentiment analysis
- [ADR-008](docs/adr/ADR-008-finbert-sentiment-analysis.md) - FinBERT sentiment analysis
- [ADR-009](docs/adr/ADR-009-sentiment-driven-asset-selection.md) - Sentiment-driven asset selection
- [ADR-010](docs/adr/ADR-010-airflow-orchestration.md) - Airflow orchestration strategy
- [Full ADR Index](docs/adr/README.md) - All architectural decisions

**📖 Essential Guides**:
- [Airflow Operations Guide](docs/guides/airflow-operations.md) - Complete Airflow workflow guide
- [Common Tasks](docs/guides/common-tasks.md) - Step-by-step task guides
- [Configuration](docs/guides/configuration.md) - Complete configuration reference
- [Architecture Overview](docs/architecture/overview.md) - System design and data flow

**📝 Development Sessions**: [docs/sessions/README.md](docs/sessions/README.md) - Session logs and learnings

---

## Key Architectural Principles

1. **Airflow-Native Orchestration**: All trading workflows as DAGs. Task dependencies, XCom for data passing, built-in retry/scheduling/monitoring. See [ADR-010](docs/adr/ADR-010-airflow-orchestration.md).

2. **Agent Autonomy**: Each agent operates independently with own strategy and personality. No inter-agent coordination. See [ADR-001](docs/adr/ADR-001-asset-based-architecture.md).

3. **Multi-Layer Risk Management**:
   - **Agent Level**: Position sizing, stop losses, daily trade limits
   - **Company Level**: Total exposure caps, correlation monitoring, circuit breakers
   - **Manual Override**: Company manager has final authority

4. **Hybrid Decision-Making**: Traditional TA (fast, <10ms) + Multi-source sentiment (News 40%, Reddit 25%, SEC 25%) + Algorithmic synthesis (60% sentiment + 40% technical). See [ADR-002](docs/adr/ADR-002-multi-source-sentiment.md).

---

## Risk Management Rules (Non-Negotiable)

- **RULE_001**: No agent >10% of total capital
- **RULE_002**: Daily loss limit triggers immediate halt
- **RULE_003**: All trades must have stop losses
- **RULE_004**: Max 3 correlated positions (correlation >0.7)
- **RULE_005**: Position size ≤5% of capital
- **RULE_006**: ≤80% capital deployed
- **RULE_007**: All decisions logged and auditable
- **RULE_008**: Manual override always available

---

## Development Workflow

### Adding a New Agent

1. Create agent directory: `mkdir -p agents/agent_symbol`
2. Create `context.yaml` (copy from existing agent, modify)
3. Create Airflow DAG: `cp airflow/dags/agent_tsla_dag.py airflow/dags/agent_symbol_dag.py`
4. Update DAG config: `agent_id`, `asset`, `interval_minutes`, `schedule`, `is_crypto`
5. Test: `docker exec airflow-airflow-scheduler-1 airflow dags trigger agent_symbol_trading`
6. Monitor in Airflow UI: http://localhost:8080

**Detailed guide**: [docs/guides/common-tasks.md#adding-a-new-trading-agent](docs/guides/common-tasks.md#adding-a-new-trading-agent)

### Creating a New Airflow DAG

Use `trading_dag_factory` pattern for all trading DAGs. See `airflow/dags/trading_dag_factory.py` for implementation details.

### Creating an ADR

Use template in [docs/adr/README.md](docs/adr/README.md). Document context, decision, rationale, consequences. Link from this file.

---

## Agent Decision Flow (Airflow DAG)

```
1. Check market hours → 2. Fetch market data → 3. Analyze sentiment + technical (parallel)
→ 4. Make algorithmic decision (60% sentiment + 40% technical) → 5. Validate risk
→ 6. Execute trade (or skip if HOLD/rejected) → 7. Log performance metrics
```

**Task pipeline**: 7 tasks per DAG. XCom for inter-task data passing. See [docs/architecture/overview.md#data-flow](docs/architecture/overview.md#data-flow).

---

## Environment Variables

Required in `airflow/.env`:

```bash
# Alpaca API (required for paper trading)
ALPACA_API_KEY=your_key
ALPACA_SECRET_KEY=your_secret
ALPACA_BASE_URL=https://paper-api.alpaca.markets

# Market Data Providers (at least one required)
ALPHAVANTAGE_API_KEY=your_key  # Stocks - free: 25 calls/day
COINGECKO_API_KEY=your_key      # Crypto - free: 30 calls/min

# Optional
REDDIT_CLIENT_ID=your_id        # For Reddit sentiment
REDDIT_CLIENT_SECRET=your_secret
ANTHROPIC_API_KEY=your_key      # For future AI-based decision modes
```

**Full configuration guide**: [docs/guides/configuration.md](docs/guides/configuration.md)

---

## Directory Structure

```
Ztrade/
├── ztrade/              # Core trading library
│   ├── sentiment/       # Multi-source sentiment (News, Reddit, SEC, FinBERT)
│   ├── analysis/        # Technical analysis (RSI, SMA, trend, volume)
│   ├── decision/        # Algorithmic decision-making
│   ├── execution/       # Trade execution and risk validation
│   ├── core/            # Database, config, logging
│   ├── broker.py        # Alpaca API wrapper
│   └── market_data.py   # Market data provider
├── airflow/
│   ├── dags/            # Trading DAGs (13 agents: 7 stocks + 6 crypto)
│   ├── docker-compose.airflow.yml
│   └── .env             # Airflow environment variables
├── agents/              # Agent configs (context.yaml, personality.md)
├── db/                  # Migrations, backfill scripts
├── config/              # System configuration (company, risk, broker)
├── oversight/           # Risk management and monitoring
├── docs/                # Documentation (ADRs, guides, sessions)
└── .archive/            # Archived code (CLI, Celery, old Docker)
```

**Detailed structure**: [docs/architecture/overview.md#directory-structure](docs/architecture/overview.md#directory-structure)

---

## Code Patterns

### Multi-Source Sentiment

```python
from ztrade.sentiment.aggregator import get_sentiment_aggregator

aggregator = get_sentiment_aggregator()
sentiment = aggregator.get_aggregated_sentiment("TSLA")
# Returns: score, confidence, sources_used, agreement_level, source_breakdown
```

### Airflow Task

```python
from airflow.operators.python import PythonOperator

def my_task(**context):
    ti = context['task_instance']
    data = ti.xcom_pull(task_ids='previous_task', key='my_key')
    result = process_data(data)
    ti.xcom_push(key='result', value=result)
    return result

task = PythonOperator(task_id='my_task', python_callable=my_task, dag=dag)
```

**More patterns**: [docs/guides/common-tasks.md](docs/guides/common-tasks.md)

---

## Current Focus (2025-11-30)

**✅ Recently Completed**:
- Portfolio expansion: 3 → 13 agents (7 stocks + 6 crypto, 24/7 coverage)
- Infrastructure cleanup: CLI/Celery → Airflow orchestration (31% code reduction)
- Persona optimization: 60% token reduction (4x more interactions per session)

**🎯 Next Priorities**:
- Backtest validation for all 13 agents
- Historical data collection (60-90 days per asset)
- Multi-agent monitoring in Airflow UI

**📊 Goal**: Validate all agents through backtesting, 3-6 months paper trading before considering live trading.

---

## Notes for Claude Code

- **Always use paper trading** - `ALPACA_BASE_URL` must be paper trading endpoint
- **Never skip risk validation** - All trades must pass risk checks
- **Document architectural decisions** - Create ADRs for significant changes
- **Test in Airflow first** - Manually trigger DAGs via UI before automation
- **Update documentation** - Keep guides and ADRs current with code changes
- **Airflow best practices**: XCom for small data (<1MB), idempotent tasks, appropriate retries, task dependencies (`>>`), monitor UI for errors

**Archived Components** (2025-11-22): CLI commands, Celery orchestration, old Docker infrastructure. See `.archive/` directory. Replaced by Airflow DAG-based orchestration.

---

**Last Updated**: 2025-11-30
**Version**: 5.0 (Optimized - 47% token reduction, Airflow-based, 13 agents)
