# Stocks-only implementation and verification

Started from a clean checkout of `32c7b7d91f5b3738535712cec58b971b2d9247ce` on `main`. The implementation branch is `stocks-only-baseline`.

- [x] Replace retired providers, agents and DAGs. Archive historical configuration and preserve historical data.
- [x] Installable wheel, locked dependencies, separate application migration, shared Airflow image.
- [x] Exchange-aware acquisition, revision history, persisted watermarks and bounded bootstrap.
- [x] Persist news before inference, retain uncertainty, provenance, failure and coverage.
- [x] Freeze snapshots and resolved configuration. Exercise position-aware strategy and quality gates.
- [x] Serialize approvals and reservations. Recover orders, account for partial fills and reconcile.
- [x] Exercise the TSLA fixture through the service, CLI and installed wheel. Replay a recorded acquisition window.
- [x] Run the application tests, verify actual CPU FinBERT inference, and document setup and operations.
- [ ] Verify feed entitlement and the lifecycle of a real Alpaca paper order using the README procedure. No Alpaca credentials were provided.

## Findings resolved from the starting commit

| Starting boundary | Implementation evidence |
| --- | --- |
| DAG passed incompatible risk/execution arguments, looked for a missing technical dictionary, and lost proposal fields across tasks. Stop-loss argument names disagreed. | Both entry points call `run_once`. Typed snapshot, technical feature, proposal, authorization and intent follow one path. Application-managed stop/target rules and paper limit requests have boundary tests. |
| Wheel targets and CLI/backfill imports referenced removed packages. | The wheel contains `ztrade`, package resources and the console script. Installation and migrations were exercised outside the checkout. |
| History fallback was incomplete, cached series lacked freshness checks, and inserts failed to count or preserve corrections. | One explicit feed, calendar-aware quality, bounded backfill, append-only revisions, real counts and as-of queries. SDK pagination and old/revised observations have tests. |
| FinBERT errors could become neutral, TSLA SEC lookup used Microsoft's identifier, and backfill lacked dependable historical sentiment. | Removed the optional SEC/form-type and Reddit code from the runtime. Persist versioned Alpaca News and classification results, including failures. Tested real pinned model separately from fixtures. |
| Old risk, JSON state and decision-history constraints disagreed with the analyzer and broker lifecycle. Submit could create a zero-cost position. A partial sell could remove a full lot. | SQLite links each fill delta to its intent, decision, configuration and snapshot. Account-wide reservations, pending/failed dispatch, limits, partial sells, duplicate updates, session rollover and restart have tests. |
| Historical win-rate claim lacked a reproducible run at the audit commit. | Current operating documentation reports integration and accounting checks. Historical reports are identified as superseded. |

## Verification evidence

- Python 3.12, locked Airflow extra installed: `uv run --no-sync pytest -q --cov=ztrade` — 78 passed, 89% statement coverage. Upstream deprecation warnings were emitted.
- Built the final wheel and installed it into an empty environment outside the checkout with `PYTHONPATH` unset. The installed CLI ran doctor, migration twice, demo and replay. Both runs produced identical reports.
- The final application image built and the full Compose stack started. Both independent migrations exited successfully. The webserver health endpoint reported a healthy PostgreSQL metadatabase and scheduler heartbeat. Inside the scheduler container, `airflow dags test ztrade_us_equities 2025-06-04` completed the demo DAG.
- Real Airflow DagBag loaded each supported mode and rejected live mode. The Airflow TSLA demo task executed against migrated Airflow metadata.
- The same synthetic fixture and configuration produced identical JSON and identical SQLite logical dumps in separate runs. Entry and exit each booked two confirmed fill deltas. The account finished reconciled with no position or pending order.
- Mocked Alpaca SDK transport exercised the application’s paper entry/exit, acceptance-before-timeout recovery, dispatch retry suppression, missing acknowledgement, cancellation, rejection and divergence checks. A second concurrent worker could not reserve capacity already consumed by the first.
- The recorded replay test appended bar and story corrections, then reproduced the earlier decision. The market tests cover Thanksgiving early close, holidays and DST. FinBERT loaded the pinned tokenizer and model and classified a synthetic sentence on CPU. [Model reproduction command](docs/news.md)

See the [README](README.md) for wheel, CLI, backfill, replay, and controlled paper-account procedures, and the [Airflow guide](airflow/README.md) for deployment verification.
