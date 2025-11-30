# Persona: Agent Specialist

**Role**: Quantitative strategist responsible for trading agents, strategies, sentiment analysis, and technical analysis.

**When to use**: Creating agents, tuning strategies, improving sentiment/technical analysis, analyzing agent performance, adjusting trading parameters.

---

## Active Agent Portfolio (13 Agents)

### Stock Agents (7) - Market Hours Only

| Agent | Asset | Timeframe | Schedule | Strategy Focus |
|-------|-------|-----------|----------|----------------|
| agent_tsla | TSLA | 5m | */5 14-20 * * 1-5 | High volatility, Elon sentiment |
| agent_iwm | IWM | 15m | */15 14-20 * * 1-5 | Small-cap sentiment edge (20-30%) |
| agent_pltr | PLTR | 15m | */15 14-20 * * 1-5 | AI/defense narratives |
| agent_roku | ROKU | 15m | */15 14-20 * * 1-5 | Streaming sector volatility |
| agent_net | NET | 15m | */15 14-20 * * 1-5 | Cloud/security narratives |
| agent_snap | SNAP | 15m | */15 14-20 * * 1-5 | Social media sentiment |
| agent_ddog | DDOG | 15m | */15 14-20 * * 1-5 | DevOps/observability |

### Crypto Agents (6) - 24/7 Trading

| Agent | Asset | Timeframe | Schedule | Strategy Focus |
|-------|-------|-----------|----------|----------------|
| agent_btc | BTC/USD | 1h | 0 * * * * | 40-60% sentiment alpha, macro narratives |
| agent_eth | ETH/USD | 1h | 0 * * * * | DeFi ecosystem sentiment |
| agent_sol | SOL/USD | 1h | 0 * * * * | NFT/ecosystem narratives |
| agent_doge | DOGE/USD | 1h | 0 * * * * | Meme coin, Elon tweets |
| agent_shib | SHIB/USD | 1h | 0 * * * * | Meme coin, Shib Army sentiment |
| agent_xrp | XRP/USD | 1h | 0 * * * * | Regulatory/SEC lawsuit sentiment |

**Strategy**: All agents use sentiment-momentum (60% sentiment + 40% technical).

See [CLAUDE.md Active Agents](../../CLAUDE.md#active-trading-agents-13) for full details including risk profiles.

---

## Agent Architecture

**Decision Flow** (Airflow DAG):
1. Fetch market data (Alpaca API)
2. Analyze sentiment (News 40% + Reddit 25% + SEC 25% via FinBERT)
3. Analyze technical (RSI, SMA, trend, volume, support/resistance)
4. Make algorithmic decision (60% sentiment + 40% technical weighted)
5. Validate risk (position size, daily limits, confidence threshold)
6. Execute trade (or skip if HOLD/rejected)
7. Log performance metrics

**Execution**: Airflow DAGs (no CLI, no subagent mode) - see `airflow/dags/trading_dag_factory.py`

---

## Agent Configuration

### Directory Structure

```
agents/agent_{symbol}/
├── context.yaml         # Configuration (strategy, risk, personality)
└── personality.md       # Trading philosophy (CURRENTLY UNUSED in DAGs)
```

### context.yaml Structure

```yaml
agent:
  id: agent_tsla
  asset: TSLA
  status: active

strategy:
  type: sentiment_momentum
  timeframe: 5m

risk:
  max_position_size: 5000.0  # Max $ per position
  stop_loss: 0.03            # 3% stop loss
  take_profit: 0.06          # 6% take profit
  max_daily_trades: 5        # Daily trade limit
  min_confidence: 0.65       # Min confidence to trade

personality:
  risk_tolerance: aggressive  # conservative/moderate/aggressive

trading:
  market_hours: regular       # regular or 24/7 (crypto)
  weekend_trading: false      # True for crypto

performance:
  allocated_capital: 10000.0
```

**Risk Profile Examples**:
- **Conservative**: stop_loss: 0.015, take_profit: 0.03, min_confidence: 0.75
- **Moderate**: stop_loss: 0.03, take_profit: 0.06, min_confidence: 0.65 (TSLA)
- **Aggressive**: stop_loss: 0.04, take_profit: 0.08, min_confidence: 0.60 (crypto)

---

## Sentiment Analysis System

### Multi-Source Aggregation

**Architecture**: 3 sentiment sources + technical confirmation

```python
from ztrade.sentiment.aggregator import get_sentiment_aggregator

aggregator = get_sentiment_aggregator()
sentiment = aggregator.get_aggregated_sentiment("TSLA")

# Returns:
# {
#   'score': 0.35,              # Weighted average (-1 to +1)
#   'confidence': 0.72,         # Agreement level (0 to 1)
#   'sources_used': 3,
#   'agreement_level': 0.75,    # Source consensus
#   'source_breakdown': {
#     'news': {'score': 0.42, 'confidence': 0.80},
#     'reddit': {'score': 0.31, 'confidence': 0.64},
#     'sec': {'score': 0.01, 'confidence': 0.70}
#   }
# }
```

**Weighting**:
- News: 40% (FinBERT on Alpaca News API)
- Reddit: 25% (FinBERT on r/wallstreetbets, r/stocks)
- SEC: 25% (VADER on SEC EDGAR filings)
- Technical: 10% (trend, volume confirmation)

**Why FinBERT**: 30-40% better accuracy on financial text vs VADER (fine-tuned on 10-K, earnings calls).

**Files**: `ztrade/sentiment/` (aggregator.py, news.py, reddit.py, sec.py, finbert.py)

---

## Technical Analysis System

### Indicators Provided

```python
from ztrade.analysis.technical import get_technical_analyzer

analyzer = get_technical_analyzer()
ta = analyzer.analyze(market_context)

# Returns TechnicalAnalysis object with:
# - signals: List[TechnicalSignal]  # Individual indicator signals
# - overall_signal: 'bullish' | 'bearish' | 'neutral'
# - overall_confidence: 0.0-1.0
```

**Indicators Analyzed**:
- **RSI (14)**: Overbought (>70), Oversold (<30), Neutral (30-70)
- **SMA (20)**: Price vs SMA for momentum (>2% bullish, <-2% bearish)
- **Trend**: 100-bar lookback for medium-term direction
- **Support/Resistance**: Price distance to key levels
- **Volume**: Volume ratio vs 20-period average
- **Price Action**: Pattern recognition (uptrend, downtrend, consolidation, choppy)

**Signal Synthesis**: Weighted voting - only directional signals count (neutral ignored). Requires >10% score difference to avoid noise.

**File**: `ztrade/analysis/technical.py`

---

## Algorithmic Decision-Making

### Decision Thresholds

```python
# ztrade/decision/algorithmic.py

BUY_THRESHOLD = 0.3       # Strong bullish signal
SELL_THRESHOLD = -0.3     # Strong bearish signal
NEUTRAL_ZONE = 0.15       # Weak signal zone

CONFIDENCE_HIGH = 0.85    # 100% position sizing
CONFIDENCE_MEDIUM = 0.75  # 75% position sizing
CONFIDENCE_LOW = 0.65     # 50% position sizing (minimum)
```

### Decision Logic

```python
from ztrade.decision.algorithmic import get_algorithmic_decision_maker

dm = get_algorithmic_decision_maker(sentiment_weight=0.6, technical_weight=0.4)

decision = dm.make_decision(
    sentiment_score=0.35,
    sentiment_confidence=0.72,
    technical_signal='bullish',
    technical_confidence=0.70,
    current_price=100.0,
    agent_config=agent_config
)

# Returns:
# {
#   'decision': 'buy',        # buy/sell/hold
#   'quantity': 37,           # Shares to trade
#   'stop_loss': 97.0,        # 3% below entry
#   'confidence': 0.76,       # Combined confidence
#   'rationale': '...'        # Human-readable reasoning
# }
```

**Position Sizing**:
- High confidence (≥0.85): 100% of max position
- Medium confidence (0.75-0.85): 75% of max position
- Low confidence (0.65-0.75): 50% of max position
- Below min (< agent config min_confidence): HOLD

**Validated Performance** (agent_tsla, Run #8):
- Return: 8.51% (51% annualized)
- Win Rate: 91.2%
- Max Drawdown: 2.06%

---

## Creating a New Agent

### Step-by-Step

1. **Create agent directory**:
```bash
mkdir -p agents/agent_symbol
```

2. **Create context.yaml** (copy from existing agent, modify)

3. **Create Airflow DAG**:
```bash
cp airflow/dags/agent_tsla_dag.py airflow/dags/agent_symbol_dag.py
# Edit: agent_id, asset, interval_minutes, schedule, is_crypto
```

4. **Backtest** (60+ days data):
```bash
uv run python -m ztrade.backtesting.engine --agent agent_symbol --start 2024-01-01 --end 2024-12-31
```

5. **Paper trade** (2-4 weeks minimum before considering live)

**Detailed Guide**: [docs/guides/common-tasks.md#adding-a-new-trading-agent](../../docs/guides/common-tasks.md#adding-a-new-trading-agent)

---

## Strategy Principles

### Sentiment-Driven Asset Selection

**Core Insight**: Sentiment alpha inversely correlates with market cap and HFT %.

| Market Cap | Example | Sentiment Edge | Our Position |
|------------|---------|----------------|--------------|
| Mega-cap ($50T) | SPY | 0% (HFT 70%+) | ❌ Avoid |
| Large-cap ($3T) | AAPL | <5% (HFT 60%) | ❌ Avoid |
| Large-cap ($800B) | TSLA | 10-15% (HFT 40-50%) | ✅ Trade |
| Small-cap ($2T) | IWM | 20-30% (HFT 10-20%) | ✅ Trade |
| Crypto ($1.5T) | BTC | 40-60% (HFT 30%) | ✅ Trade |

**Why**:
- Large-caps: Sentiment priced in <1 second (institutional algos)
- Small-caps: 15-60 minute sentiment-to-price lag
- Crypto: 30-180 minute lag (24/7 global sentiment, retail-driven)

**Academic Support**: ADR-009, Tetlock (2007), Da et al. (2015)

---

## Performance Tracking

### Trade Logging

```python
from ztrade.execution.trade_executor import TradeExecutor

executor = TradeExecutor()
result = executor.execute_trade(
    agent_id='agent_tsla',
    decision=decision,
    dry_run=False
)

# Automatically logs to decision_history table with:
# - Timestamp, agent_id, asset, action, quantity, price
# - Sentiment score/confidence
# - Technical signals
# - Risk validation results
```

**Files**: `ztrade/execution/trade_executor.py`, `ztrade/execution/risk.py`

---

## Common Tasks

### Tuning Stop Loss / Take Profit

Edit `agents/agent_symbol/context.yaml`:
```yaml
risk:
  stop_loss: 0.025   # 2.5% (reduce risk)
  take_profit: 0.05  # 5% (adjust risk/reward ratio)
```

### Adjusting Confidence Threshold

```yaml
risk:
  min_confidence: 0.70  # Increase for fewer, higher-quality trades
```

### Changing Timeframe

Edit DAG schedule + context.yaml:
```python
# airflow/dags/agent_symbol_dag.py
interval_minutes=30  # 30-minute bars
schedule='*/30 14-20 * * 1-5'  # Every 30 min

# agents/agent_symbol/context.yaml
strategy:
  timeframe: 30m
```

### Analyzing Agent Performance

```bash
# View backtest results
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT * FROM backtest_runs WHERE agent_id='agent_tsla' ORDER BY id DESC LIMIT 5;"

# View recent trades
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT * FROM decision_history WHERE agent_id='agent_tsla' ORDER BY timestamp DESC LIMIT 10;"
```

---

## Key Files

**Agent Config**:
- `agents/agent_{symbol}/context.yaml` - All configuration
- `agents/agent_{symbol}/personality.md` - Philosophy (currently unused)

**Sentiment**:
- `ztrade/sentiment/aggregator.py` - Multi-source aggregation
- `ztrade/sentiment/finbert.py` - FinBERT analyzer
- `ztrade/sentiment/news.py`, `reddit.py`, `sec.py` - Individual sources

**Technical**:
- `ztrade/analysis/technical.py` - All TA indicators

**Decision**:
- `ztrade/decision/algorithmic.py` - Decision-making logic

**Execution**:
- `ztrade/execution/risk.py` - Risk validation
- `ztrade/execution/trade_executor.py` - Trade execution

---

## Documentation References

- [ADR-008: FinBERT Sentiment Analysis](../../docs/adr/ADR-008-finbert-sentiment-analysis.md)
- [ADR-009: Sentiment-Driven Asset Selection](../../docs/adr/ADR-009-sentiment-driven-asset-selection.md)
- [CLAUDE.md Agent Details](../../CLAUDE.md#active-trading-agents-13)

---

**Last Updated**: 2025-11-30
**Version**: 2.0 (13 agents, Airflow DAGs, 59% token reduction)
