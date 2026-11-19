# Results

Curated measurement data and charts referenced in the report.

- Raw CSVs from the server and `scripts/run_experiments.py` go to `results/raw/` (git-ignored).
- Copy the runs you use in the report here, renamed descriptively, e.g.
  `2026-11-20-gcp-e2small-client.csv`.
- Generate the summary and charts with:
  ```bash
  python -m analysis.report results/raw/client-*.csv --out results
  ```
  which writes `summary.csv`, `client-throughput-vs-size.png`,
  `client-upload-vs-concurrency.png`, and `client-download-vs-concurrency.png`.

Record the conditions for each committed run (VM type/region, client network, chunk size, date).

| File | Conditions | Notes |
|---|---|---|
| | | |
