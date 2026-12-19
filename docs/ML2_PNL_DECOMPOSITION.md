# ML2 PnL Decomposition Diagnostics

Research-only diagnostics emitted by ML2 when `LabelCfg.source` is `spot` or `futures`. They do not alter execution assumptions, event selection, labels, or the evidence gate.

## Per-event fields

- `raw_entry`, `raw_exit`: unadjusted market prices used by the label path.
- `entry_fill`, `exit_fill`: BT2 execution-model fills (existing fields).
- `risk_unit`: exact denominator already used by the label calculation, `qty * abs(entry_fill - stop_price)`.
- `gross_pnl_raw`: directional price PnL at raw prices, before slippage, fees, and funding.
- `gross_pnl_filled`: directional price PnL at fills, after modeled slippage but before fees and funding.
- `slippage_cost`: `gross_pnl_raw - gross_pnl_filled`; positive means execution slippage reduced PnL.
- `fees`, `funding`: existing quote-currency cost amounts.
- `gross_pnl_raw_R`, `gross_pnl_filled_R`, `slippage_R`, `fees_R`, `funding_R`: each corresponding amount divided by the exact `risk_unit`.

Accounting identity:

`R = (gross_pnl_filled - fees - funding) / risk_unit`

Equivalently:

`R = gross_pnl_raw_R - slippage_R - fees_R - funding_R`.

Funding can be negative when received. A negative `funding_R` is a credit, not a cost. Slippage reports the combined realized effect of configured base slippage and optional impact; it does not claim to separate those components.

## Compatibility

The original `R` calculation is deliberately left unchanged. New values are calculated after it and are diagnostic-only. Legacy labeling mode does not emit execution-specific diagnostics. Existing `R`, `y`, `reason`, fills, fees, funding, event counts, and evidence-gate thresholds are not redefined.

Previously generated event CSVs cannot be backfilled reliably because raw prices and the exact per-event risk unit were not stored. Run the offline research labeler again on the existing local inputs to produce the new columns; no data redownload is required.
