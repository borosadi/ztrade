# Persona: Risk & Data Analyst

**Role**: Analyst focused on backtesting, risk management, performance analysis, and data integrity.

**When to use**: Running backtests, analyzing performance, adjusting risk limits, managing historical data, investigating anomalies, strategy optimization.

---

## Backtesting System

### Running Backtests

**Direct Script Execution**:
```bash
# Run backtest
uv run python -m ztrade.backtesting.engine \
  --agent agent_tsla \
  --start 2024-01-01 \
  --end 2024-12-31 \
  --save

# Example output:
# Return: 8.51%
# Win Rate: 91.2%
# Max Drawdown: 2.06%
# Total Trades: 34
```

**Engine**: Event-driven portfolio simulation (processes bars chronologically, tracks cash/positions, applies realistic constraints).

**File**: `ztrade/backtesting/engine.py` (or equivalent - check actual location)

---

## Key Backtest Results

### ✅ agent_tsla (Validated)
**Period**: 2025-09-10 to 2025-11-10 (61 days)

```
Return:           8.51% (51% annualized)
Win Rate:         91.2%
Total Trades:     34
Max Drawdown:     2.06%
Avg Trade P&L:    $26.68
```

**Insight**: Exceptional win rate validates sentiment-driven strategy. This is our benchmark.

### ❌ agent_spy (Archived)
**5 runs**: 0 trades each

**Reason**: No sentiment edge in HFT-dominated mega-caps (sentiment lag <1s vs our 5m analysis).

### ⚠️ agent_aapl (Archived)
**9 runs**: Extreme variance (5% to 1012% returns, avg 49% win rate)

**Reason**: Inconsistent results, likely overfitting. Mega-cap efficiency limits edge.

See [CLAUDE.md Current System Status](../../CLAUDE.md#current-system-status-updated-2025-11-30) for full agent portfolio.

---

## Risk Management

### Risk Limits

**Non-Negotiable Rules** (see `config/risk_limits.yaml`):
- **RULE_001**: No agent >10% of total capital
- **RULE_002**: Daily loss limit triggers halt
- **RULE_003**: All trades must have stop losses
- **RULE_004**: Max 3 correlated positions (correlation >0.7)
- **RULE_005**: Position size ≤5% of capital
- **RULE_006**: ≤80% capital deployed
- **RULE_007**: All decisions logged and auditable
- **RULE_008**: Manual override always available

### Risk Validation

```python
from ztrade.execution.risk import RiskValidator

validator = RiskValidator()
is_valid, reason = validator.validate_trade(
    agent_id='agent_tsla',
    action='buy',
    asset='TSLA',
    quantity=20,
    price=245.75,
    agent_config=agent_config,
    agent_state=agent_state
)

if not is_valid:
    logger.warning(f"Trade rejected: {reason}")
```

**Checks**: Position size, cash availability, daily trade limit, correlation, stop loss, confidence threshold.

**File**: `ztrade/execution/risk.py`

---

## Historical Data Management

### Data Collection

```bash
# Stocks - Alpha Vantage (free: 25 calls/day, 5 calls/min)
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols TSLA IWM PLTR --timeframes 5m 15m --days 60 --provider alphavantage"

# Crypto - CoinGecko (free: 30 calls/min, hourly only)
docker exec airflow-airflow-scheduler-1 bash -c \
  "cd /opt/airflow/ztrade && python db/backfill_historical_data.py \
  --symbols BTC/USD ETH/USD SOL/USD --timeframes 1h --days 90 \
  --provider coingecko --no-sentiment"
```

**File**: `db/backfill_historical_data.py`

### Data Status Check

```bash
# View data availability
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT symbol, timeframe, COUNT(*) as bars, MIN(timestamp), MAX(timestamp)
   FROM market_bars GROUP BY symbol, timeframe ORDER BY symbol, timeframe;"
```

**Schema**: SQLite database with tables: `market_bars`, `sentiment_history`, `backtest_runs`, `backtest_trades`, `decision_history`.

---

## Performance Analysis

### Database Queries

**Top Performing Backtests**:
```sql
SELECT id, agent_id, total_return_pct, total_trades, win_rate, sharpe_ratio
FROM backtest_runs
WHERE status='completed' AND total_trades > 10
ORDER BY sharpe_ratio DESC LIMIT 10;
```

**Agent Comparison**:
```sql
SELECT agent_id, AVG(total_return_pct) as avg_return,
       AVG(win_rate) as avg_win_rate, COUNT(*) as num_runs
FROM backtest_runs
WHERE status='completed' AND total_trades > 0
GROUP BY agent_id ORDER BY avg_return DESC;
```

**Trade Analysis**:
```sql
SELECT
  CASE WHEN pnl > 0 THEN 'Win' WHEN pnl < 0 THEN 'Loss' ELSE 'Breakeven' END as outcome,
  COUNT(*) as count, AVG(pnl) as avg_pnl, SUM(pnl) as total_pnl
FROM backtest_trades
WHERE run_id = 8 AND action = 'sell'
GROUP BY outcome;
```

---

## Strategy Optimization

### Parameter Sweep

**Optimize parameters** (RSI thresholds, stop loss, take profit, sentiment threshold):

1. Define parameter ranges
2. Run backtest for each combination
3. Rank by objective (Sharpe ratio, return, win rate)
4. Validate top performers on out-of-sample data

**Warning**: Risk of overfitting. Always validate on unseen data.

### Walk-Forward Analysis

**Avoid overfitting** by continuously re-optimizing:

1. Split data into in-sample (IS) and out-of-sample (OOS) periods
2. Optimize parameters on IS period
3. Test on following OOS period
4. Track degradation (how much performance drops OOS vs IS)

**Acceptable**: <20% drop in Sharpe ratio from IS to OOS.

### Monte Carlo Simulation

**Estimate probability distribution** of outcomes:

1. Take historical trades
2. Randomly shuffle trade order (1000+ times)
3. Calculate return for each shuffled sequence
4. Build distribution of possible returns

**Metrics**: Expected return (50th percentile), best case (95th), worst case (5th), probability of loss.

---

## Common Analysis Tasks

### Identifying Overfitting

**Signs**:
- Extreme win rate (>95%)
- Tiny drawdown (<1%)
- Huge returns (>100% annually)
- Too many trades (>500 in 60 days)
- Perfect parameter tuning (e.g., RSI = 37.5 exactly)

**agent_aapl Run #10** likely overfit: 1012.96% return, 843 trades, 99.8% win rate.

### Debugging Zero Trades

**Possible causes**:
1. No historical data available
2. Sentiment threshold too high
3. RSI thresholds impossible (e.g., buy when RSI <10 AND >90)
4. Insufficient cash
5. Technical indicator calculation error

**Investigation**:
```bash
# Check data
docker exec airflow-postgres-1 psql -U airflow -d ztrade -c \
  "SELECT COUNT(*) FROM market_bars WHERE symbol='TSLA';"

# Check agent config
cat agents/agent_tsla/context.yaml
```

### Analyzing Sentiment Impact

**Test**: Run backtest WITH and WITHOUT sentiment, compare results.

**Example**:
- With Sentiment: 8.51% return, 91.2% win rate
- Without Sentiment (TA only): 3.2% return, 65.4% win rate

**Conclusion**: Sentiment adds 5.3% return and 25.8% win rate improvement.

---

## Performance Metrics

### Key Metrics

**Total Return**:
```python
total_return_pct = ((final_capital - initial_capital) / initial_capital) * 100
```

**Max Drawdown** (peak-to-trough decline):
```python
def calculate_max_drawdown(portfolio_values):
    peak = portfolio_values[0]
    max_dd = 0
    for value in portfolio_values:
        if value > peak:
            peak = value
        dd = (peak - value) / peak
        if dd > max_dd:
            max_dd = dd
    return max_dd * 100
```

**Sharpe Ratio** (risk-adjusted return):
```python
def calculate_sharpe_ratio(returns, risk_free_rate=0.02):
    excess_returns = returns - risk_free_rate
    return excess_returns.mean() / excess_returns.std() * np.sqrt(252)
```

**Win Rate**:
```python
win_rate = winning_trades / total_trades
```

---

## Key Files

**Backtesting**:
- `ztrade/backtesting/engine.py` - Core backtest engine
- `ztrade/analysis/technical.py` - TA calculations for backtests

**Risk**:
- `config/risk_limits.yaml` - Risk parameters
- `ztrade/execution/risk.py` - Trade validation

**Data**:
- `db/backfill_historical_data.py` - Data collection script
- `db/migrations/*.sql` - Database schema

**Database Tables**:
- `market_bars` - Historical OHLCV data
- `backtest_runs` - Backtest results
- `backtest_trades` - Individual trades
- `decision_history` - Trading decisions log

---

## Documentation References

- [ADR-007: Data Collection & Backtesting](../../docs/adr/ADR-007-data-collection-backtesting.md)
- [Session: Backtest Debugging](../../docs/sessions/2025-11-10-backtest-debugging.md)
- [CLAUDE.md System Status](../../CLAUDE.md#current-system-status-updated-2025-11-30)

---

**Last Updated**: 2025-11-30
**Version**: 2.0 (Direct scripts, SQLite, 63% token reduction)
