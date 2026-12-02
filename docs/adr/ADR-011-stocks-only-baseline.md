# ADR 011 · US equity research baseline

The November 2025 ADRs and session reports describe a retired application. The published TSLA performance claim lacks a reproducible run from the audited commit. This decision supersedes the earlier active configurations and performance assumptions.

## Decision

Run one deterministic, position-aware research strategy against individual US equities. A versioned immutable observation feeds the technical analyzer and document-level FinBERT evidence. Application services coordinate decisions, reservations, broker messages and confirmed fills. Both the CLI and Airflow use these services. Model inference is outside the scheduler parser.

Use an additive SQLite schema on a single local filesystem. Serialize account changes and keep durable client IDs across restarts. Initialize a new paper ledger from a dedicated, empty Alpaca paper account. Keep historical databases, reports, agent state and migrations as historical artifacts. The active schema cannot establish feed, acquisition time or model revision for old observations, so it excludes them from baseline decisions.

A buy requires current market, news and account evidence. A held position has configured protective, reversal and time exits evaluated during regular-session cycles. Paper validation requires observation of actual account, order and fill state. Fixture outcomes exercise accounting and establish no investment performance.
