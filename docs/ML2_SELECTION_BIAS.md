# ML2 Selection-Bias Diagnostics

## Scope

The functions in `ml2/selection_bias.py` are offline research diagnostics. They do
not submit orders, change portfolio limits, or authorize a model. The current
single-pipeline research runner intentionally records
`selection_bias.status = not_computed`: a complete, reproducible,
timestamp-aligned matrix of all candidate strategy return streams has not yet
been produced from a real historical experiment.

## Input contract

Both diagnostics accept a finite two-dimensional matrix:

- rows: distinct candidate strategies or model configurations actually evaluated;
- columns: the same chronological observations, aligned across every row;
- values: net returns after the same fee, slippage, and execution-cost assumptions.

Do not pass gross returns for some candidates and net returns for others. Do
not count repeated runs, parameter variants, or correlated candidates as
independent trials without preserving their actual return streams. The raw
trial count is reported separately from the correlation-adjusted estimate.

## Effective number of trials

`effective_trial_count` computes the eigenvalue participation ratio of the
candidate-return correlation matrix:

`N_eff = (sum(lambda))^2 / sum(lambda^2)`

The result is bounded by one and the raw number of candidates. It is a
correlation-based approximation, not a universal or exact count of independent
research decisions. It must not replace a complete experiment registry.

## Deflated Sharpe Ratio

`deflated_sharpe_ratio(matrix, selected_index)` compares the selected
candidate's sample Sharpe ratio with an estimated expected maximum Sharpe under
multiple testing. It uses the effective-trial estimate, the cross-candidate
Sharpe dispersion, and the selected return stream's sample skewness and
non-excess kurtosis. Sharpe ratios are not annualized: their frequency is the
frequency of the supplied observations.

The returned `dsr` is a probability-like statistic under the method's
assumptions, not a probability of future profit and not a pass/fail decision.
The full set of candidate trials must be supplied; omitting abandoned or failed
experiments understates selection.

## Probability of Backtest Overfitting

`probability_backtest_overfitting(matrix, n_splits)` applies combinatorially
symmetric cross-validation (CSCV). The observation sequence is divided into
contiguous blocks; each half/half block partition is considered. The candidate
with the highest in-sample Sharpe is ranked by its out-of-sample Sharpe among
all candidates. PBO is the fraction of partitions where its out-of-sample
relative rank falls below the median.

This requires enough observations in every in-sample and out-of-sample subset
to estimate a sample standard deviation. Degenerate partitions fail closed.
The output is a selection-instability diagnostic, not a forecast or a
standalone acceptance criterion.

## Current repository integration status

The existing `bt2.research.walk_forward` callback contract validates and retains
only a scalar score and trade count for each parameter candidate. It does not
retain the timestamp-indexed per-observation net-return stream needed by CSCV.
Likewise, the current ML2 report stores aggregate OOS statistics for one
candidate pipeline, while the 30-day findings document records aggregate
strategy summaries; neither is a complete aligned trial matrix.

The `bt2.experiment_ledger` module defines a fail-closed data contract for this
evidence. Each attempted candidate must have a unique identity, a
configuration SHA-256, a status, and a complete per-bar stream of simple net
portfolio returns. Shared metadata records the dataset hash, symbol universe,
evaluation window, bar interval, common cost model, and the zero-return
convention for bars with no open position. Timestamps must form the complete
declared grid and match exactly across all candidate streams. Failed or
discarded attempts remain represented; a ledger cannot produce a matrix if
any attempted candidate lacks a complete return stream.

A first producer now exists in `bt2.strategy_adapter.evaluate_bt2_candidate`.
It reuses the repository's historical indicator/context preparation, calls
`strategies.select_signal` on completed candles, converts actionable signals
to BT2 events, and evaluates them with `bt2.engine.simulate`. A signal at the
close of the candle immediately before the scored window may enter at the
first scored candle's open. The adapter returns one portfolio-level simple net
return for each candle in the inclusive evaluation window, and rejects
misaligned symbol timestamp grids rather than silently intersecting them.
It does not use the legacy backtest execution engine.

The `run_bt2_candidate_experiments` wrapper connects this producer directly to
the fixed-window candidate ledger runner. It uses the same frames, simulation
settings, and evaluation window for every candidate. Before running, it checks
that the metadata symbol universe and order, evaluation bounds, bar interval,
and non-empty cost-model description match the supplied frames and options.
The ledger validator then checks the dataset-hash format, candidate identities,
and complete timestamp-aligned return streams.

The adapter and runner boundary have tests for BT2 execution, evaluation
window alignment, timestamp-grid rejection, metadata mismatch rejection, and
successful construction of a complete multi-candidate ledger. The
signal-to-execution test uses a controlled signal stub to isolate the adapter
contract; it is not evidence that every unmocked strategy produces correct
signals on a representative historical dataset.

The adapter does not persist ledgers or calculate DSR/PBO. The caller must
supply the dataset hash and ensure it is the hash of the actual source data;
the adapter checks its format but does not independently recompute it. The
caller must also freeze and record the strategy-relevant global configuration
(including filter switches and thresholds) so candidate hashes and experiment
metadata identify the actual research setup. The existing `walk_forward`
scalar callback contract remains unchanged.

Until a real historical run produces a complete ledger, its data/configuration
provenance is independently checked, and the resulting matrix is validated,
the runner must keep reporting `selection_bias.status = not_computed`. This is
an intentional evidence boundary, not a failed calculation.

## Required safeguards before research integration

1. Record every attempted candidate, including unsuccessful and discarded
   trials, parameter/configuration hashes, data versions, and selection decisions.
2. Construct one timestamp-aligned matrix of candidate net portfolio returns
   using identical execution assumptions and a documented no-position return.
3. Preserve temporal dependence and common timestamps across assets when
   creating observations; never shuffle individual rows independently.
4. Report raw trials and effective trials together, plus the DSR and PBO
   assumptions and parameters.
5. Report confidence intervals or sensitivity analysis where the chosen
   methodology supports them.
6. Keep these diagnostics separate from the existing ML2 evidence gate until
   ledger completeness, cost consistency, temporal integrity, and end-to-end
   reproducibility are independently tested.

## Reproducibility

The ML2 research report records input and selected source-file SHA-256 hashes,
Python/platform information, package versions, random seed, and an optional
Git commit identifier. A missing Git commit identifier is reported as null;
it must not be inferred from a branch name.
