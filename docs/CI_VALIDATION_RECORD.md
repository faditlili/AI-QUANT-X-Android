# CI Validation Record

## Scope

This record tracks automated validation of the `testing/research-complete-v2` branch. The project is intended for paper simulation only; CI validation does not authorize or perform live trading.

## Automated checks

The GitHub Actions workflow `.github/workflows/tests.yml` runs on pushes to `testing/**` and pull requests targeting `main`. It:

1. Checks out the repository.
2. Sets up Python 3.11.
3. Installs `requirements-dev.txt`.
4. Runs `python -m unittest discover -s tests -p "test_*.py" -v`.
5. Runs `python preflight.py` as the paper-only deployment preflight.

## Previously verified run

- Workflow: **Python tests**
- Run: [#383](https://github.com/faditlili/AI-QUANT-X/actions/runs/48288525769)
- Commit: `dc3b21f621058ad0598acaf26dc514aaa706744e`
- Result: **success**
- Job: `unit-tests` — success
- Unit-test step: success
- Paper-only preflight step: success

This confirms that the workflow completed successfully for that commit. It does not establish that every local Android/Termux run is deterministic or that historical strategy performance has been validated.

## Termux follow-up

A separate local run previously reported one intermittent failure in
`Preflight.test_paper_only_scan_closes_every_source_file`, while a rerun of that test alone passed. This remains a platform/order-sensitive item to verify with a full local suite using ResourceWarning diagnostics. CI success on Ubuntu/Python 3.11 is not a substitute for that Android/Termux check.

## Interpretation and limits

- Passing unit tests and preflight are software-quality checks, not evidence of profitability.
- No live orders, exchange credentials, or real-money execution are part of this validation.
- The BT2 historical experiment must be run against an identified historical dataset before any performance conclusions are recorded.
- Record future run IDs, commit SHAs, environment details, and failures here; do not convert missing measurements into assumed results.
