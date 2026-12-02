# Ledger and limits

The SQLite migration adds the `stock_*` account tables alongside the ingestion tables. It does not consume historical positions, reinterpret migrated market history, or import manually edited account JSON. The first paper reconciliation binds the ledger to a specific flat, positive-cash USD account with no open orders. Use one shared local filesystem database for all workers trading that account. A second independent ledger for the same paper account would bypass the reservation lock.

Each decision records the complete proposal, immutable feature snapshot, and resolved configuration. Each intent references its decision. A stable client order ID identifies cumulative fill reports. For example, to follow executions to their inputs:

```sql
SELECT i.client_order_id, i.symbol, i.side, i.status, f.quantity, f.notional,
       f.realized_pnl, d.decision_id, d.snapshot_id, d.payload, s.payload AS snapshot
FROM stock_intents i
JOIN stock_decisions d USING (mode, decision_id)
JOIN stock_snapshots s USING (snapshot_id)
LEFT JOIN stock_fills f USING (client_order_id)
ORDER BY i.created_at, f.cumulative_quantity;
```

## Authorization

A SQLite `BEGIN IMMEDIATE` transaction serializes approval, exposure reservation and intent creation across the account. One outstanding order per symbol and whole shares only. DAY limit buys use the ask rounded up to an equity tick, sells use the bid rounded down. The entry can spend the smallest of these dollar amounts:

- Available ledger cash or broker buying power, whichever is lower, less outstanding buy reservations
- Account equity times the per-position fraction
- Account equity times the total-exposure fraction, less current holdings and outstanding buy reservations
- Account equity times the risk-per-trade fraction divided by the configured protective stop fraction

Share quantity rounds down. Equity is cash plus marked position value. Existing exposure uses the greater of cost basis or marked value for each position. Paper risk checks require broker marks. Open broker orders may already reduce quoted buying power, so the reservation check can conservatively count some funds twice. Authorization counts current and pending symbols toward the position limit. Existing positions can only be held or reduced.

The New York exchange civil date identifies each regular session. The trade-count limit counts authorized buy intents, including later cancellations and rejects. The daily loss halt compares realized losses net of realized gains in today's DAY orders with the configured fraction of initial bound account cash. Unrealized losses are outside this metric. Average-cost accounting allocates the remaining basis proportionally for a partial sale. Fills use the increase in broker-reported cumulative filled quantity and notional. A broker update reflecting several executions therefore produces one combined delta. The ledger preserves the broker report timestamp and attributes the delta to the authorized DAY session even if recovered later. Cash adjustments, fees, splits and other external activity that cause divergence need manual review.

## Dispatch and reconciliation

Only the worker claiming the durable reservation may submit. The claim checks quote expiry, session and account state. An ambiguous response leaves the intent pending with its reservation. Lookup by client order ID recovers an accepted order after a crash. A claimed intent missing at the broker keeps the account halted until reviewed. Only a confirmed cancellation, expiry, rejection or filled quantity releases the corresponding reservation.

Entry authorization requires recent matching broker state. Unknown inventory, account identity or open orders can also prevent a sale whose available quantity cannot be verified. Loss limits and entry-count halts still permit verified reductions. Cancellation is available independently of these checks. Confirmed fills update cash, shares and realized P&L transactionally. Duplicates and older updates have no additional effect. Terminal orders can still absorb increased cumulative fills from delayed reports. A decrease in cumulative quantity or corrected notional at the same quantity triggers investigation before further entries.
