# Ztrade Persona System

## Problem Statement

The full `CLAUDE.md` context (~15K tokens) exceeds practical limits for focused development. Role-based personas provide targeted context (67% token reduction), enabling 4x more interactions per session.

---

## Quick Selector

| Your Task | Use This Persona |
|-----------|------------------|
| Airflow DAGs / Database / Docker / Infrastructure | [Airflow Platform Engineer](airflow-platform-engineer.md) |
| Agents / Strategies / Sentiment / Technical Analysis | [Agent Specialist](agent-specialist.md) |
| Backtesting / Risk / Data Analysis / Performance | [Risk & Data Analyst](risk-data-analyst.md) |
| Cross-cutting concerns or initial orientation | Full [CLAUDE.md](../../CLAUDE.md) |

**3 Personas** (down from 4):
- ✅ **Airflow Platform Engineer** - DAGs, database, infrastructure
- ✅ **Agent Specialist** - Agents, strategies, sentiment/TA
- ✅ **Risk & Data Analyst** - Backtesting, risk, performance
- ❌ Dashboard Developer (archived - dashboard no longer active)

---

## Common Reference

### System Overview

- **Tech Stack**: Python 3.10+, Apache Airflow 2.7+, SQLite, Alpaca API, Docker
- **Orchestration**: Airflow DAGs using `trading_dag_factory` pattern
- **Agents**: 13 trading agents (7 stocks + 6 crypto)
  - **Stocks (market hours)**: TSLA (5m), IWM, PLTR, ROKU, NET, SNAP, DDOG (all 15m)
  - **Crypto (24/7)**: BTC, ETH, SOL, DOGE, SHIB, XRP (all 1h)
- **Strategy**: Sentiment-momentum (60% sentiment + 40% technical)
- **Database**: SQLite with market_bars, sentiment_history, backtest_runs, decision_history tables

### Risk Rules (Non-Negotiable)

- **RULE_001**: No agent >10% of total capital
- **RULE_002**: Daily loss limit triggers halt
- **RULE_003**: All trades must have stop losses
- **RULE_004**: Max 3 correlated positions (correlation >0.7)
- **RULE_005**: Position size ≤5% of capital
- **RULE_006**: ≤80% capital deployed
- **RULE_007**: All decisions logged and auditable
- **RULE_008**: Manual override always available

See [CLAUDE.md Risk Rules](../../CLAUDE.md#risk-management-rules-non-negotiable) for full details.

---

## Decision Tree

```
What is the primary task?

├─ Airflow DAGs, database, Docker, data backfill?
│  └─→ Airflow Platform Engineer

├─ Trading agents, strategies, sentiment, TA?
│  └─→ Agent Specialist

├─ Backtesting, risk analysis, data collection, performance?
│  └─→ Risk & Data Analyst

└─ Cross-cutting architecture, strategic decisions, onboarding?
   └─→ Full CLAUDE.md
```

---

## File/Directory Mapping

| Directory/File | Persona |
|----------------|---------|
| `airflow/dags/` | Airflow Platform Engineer |
| `db/migrations/`, `db/backfill_historical_data.py` | Airflow Platform Engineer |
| `agents/agent_*/` | Agent Specialist |
| `ztrade/sentiment/`, `ztrade/analysis/` | Agent Specialist |
| `ztrade/decision/`, `ztrade/execution/` | Agent Specialist |
| `ztrade/backtesting/`, `config/risk_limits.yaml` | Risk & Data Analyst |
| `ztrade/core/database.py`, `ztrade/broker.py` | Airflow Platform Engineer |

---

## When to Use Full CLAUDE.md

Use the complete `CLAUDE.md` when:
- Starting a new development session (initial orientation)
- Working on cross-cutting architecture changes
- Making strategic decisions affecting multiple systems
- Onboarding new developers
- Need complete agent portfolio details

Otherwise: **Use a persona file** for focused, efficient development.

---

## Token Reduction

| File | Before | After | Reduction |
|------|--------|-------|-----------|
| README.md | 361 lines (~3,000 tokens) | 150 lines (~1,200 tokens) | 60% |
| Airflow Platform Engineer | 612 lines (~5,000 tokens) | 250 lines (~2,000 tokens) | 60% |
| Agent Specialist | 856 lines (~7,000 tokens) | 379 lines (~3,000 tokens) | 57% |
| Risk & Data Analyst | 805 lines (~6,500 tokens) | 319 lines (~2,500 tokens) | 61% |
| **Total** | **~21,500 tokens** | **~8,700 tokens** | **60% reduction** |

**Result**: 4x more interactions per session within same token budget.

---

## Best Practices

1. **Always choose one persona** - don't mix contexts
2. **Switch deliberately** - announce when changing focus areas
3. **Update immediately** - when adding features, update the relevant persona
4. **Reference links** - use links to full docs instead of duplicating content

---

## Maintenance

**Keeping Personas Updated**:
- Update relevant persona file when making changes (not all 3 + CLAUDE.md)
- Update CLAUDE.md only for major architectural changes
- Update this README if personas need reclassification

**File Locations**:
- Active: `.claude/personas/*.md`
- Archived: `.claude/personas/_archived/*.md`

---

**Last Updated**: 2025-11-30
**System Version**: 2.0 (Airflow-based, 13 agents, 60% token reduction)
