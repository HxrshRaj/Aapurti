# Aapurti: supply-chain analytics platform

PySpark medallion pipeline, time-series forecasting with honest backtests, validation against hand-computed "approved" values,
a FastAPI backend, a React dashboard, an Excel export with live formulas, Databricks notebooks and a Power BI model kit.

> **All data in this project is SYNTHETIC.** It comes from a seeded generator (`src/aapurti/generator.py`): plants, SKUs,
> suppliers, daily demand (trend + weekly and annual seasonality + noise + promo spikes), inventory movements and machine
> capacity by line. It is not real company data and nothing here describes a real business.

* **Repo:** https://github.com/HxrshRaj/Aapurti
* **Live demo:** https://aapurti.onrender.com (Render free plan: the first request after idle can take a minute)

## What it demonstrates

Python, SQL-style transformations in PySpark, ETL (bronze / silver / gold), data validation with a quarantine table,
time-series forecasting (baselines, Holt-Winters, gradient boosting) with rolling-origin backtesting, validation of pipeline
output against approved calculations, a REST API, a dashboard, and Excel / Power BI-ready reporting, in a supply-chain and
manufacturing setting (forecasting, inventory visibility, capacity planning).

## Architecture

```mermaid
flowchart LR
  G[Seeded generator<br/>SYNTHETIC CSV + JSONL] --> B[Bronze<br/>raw strings + ingest metadata]
  B --> S[Silver<br/>typed, deduped, validated]
  S -->|bad rows + reason| Q[(quarantine)]
  S --> Go[Gold<br/>daily demand · inventory position · capacity]
  Go --> F[Forecasting<br/>pandas · statsmodels · scikit-learn]
  F --> Go2[Gold<br/>forecast vs actual · backtest · model selection]
  Go --> R[Reconciliation + reference checks]
  Go2 --> SQ[(SQLite serving DB)]
  Go --> SQ
  SQ --> API[FastAPI<br/>/api/* · /export.xlsx]
  API --> UI[React + Vite dashboard]
  SQ --> PBI[Power BI star-schema CSVs]
  subgraph Batch step: local Spark
    B
    S
    Q
    Go
  end
  subgraph Serve time: no Spark
    SQ
    API
    UI
  end
```

Spark runs only in the **batch step**. The deployed demo reads pre-computed gold tables from a ~5 MB SQLite file, so it needs
no Spark cluster and no Java.

```
src/aapurti/
  generator.py            seeded synthetic data (+ deliberately corrupted rows)
  pipeline/               bronze.py silver.py gold.py run.py session.py  (plain PySpark, small testable functions)
  forecasting/            models.py backtest.py metrics.py run.py
  validation/             reference.py (approved values)  reconcile.py (source -> gold)
  calcs.py                the approved business formulas in pure Python
  serving.py              gold -> SQLite + Power BI exports
  excel.py                openpyxl workbook with real formulas
  api/main.py             FastAPI
databricks/               notebooks (.py source format) that call the same modules
reference/                hand-computed expected values + fixture dataset
powerbi/                  star-schema exports, DATA_MODEL.md, measures.dax, build instructions
frontend/                 React + Vite + TypeScript dashboard, Vitest tests
tests/                    pytest suite
scripts/run_all.py        generate -> pipeline -> forecast -> reconcile -> serving DB + Power BI exports
```

## Results (all from a real run on this repo's code)

Generated dataset (seed 42, 2023-01-01 to 2025-12-31): 3 plants, 48 SKUs, 8 suppliers, 9 production lines, 75 SKU-plant demand
series. Raw rows: 82,528 demand, 85,992 inventory movements, 9,864 capacity. About 2% of rows were deliberately corrupted.

### Pipeline run time

Local Spark 3.5.3 (`local[*]`, 2 GB driver), Parquet, Ubuntu 24.04 under WSL2 on a 12-thread laptop, with the repo on a Windows
drive mounted into WSL (`/mnt/c`, slow IO, so treat these as pessimistic):

| Stage | Seconds |
|---|---:|
| Bronze (ingest 8 files) | 33.6 |
| Silver (type, validate, quarantine) | 41.8 |
| Gold (3 tables) | 16.0 |
| **Spark pipeline total** | **91.4** |
| Forecasting backtest + final forecasts (75 series x 5 models x 7 origins) | 448.9 |
| Data generation | 3.9 |

Row counts after the run: silver 80,556 demand / 84,639 movements / 9,834 capacity; quarantined 1,972 / 1,353 / 30.

### Backtest: forecast accuracy by model

Rolling-origin evaluation: 6 origins, each forecasting the next 28 days (origins 2025-07-16 ... 2025-12-03, last window ends
2025-12-31), every model refit at every origin using only data up to the origin. 12,600 forecast points per model. Lower is
better. Groups are SKU volume classes (A = high, B = medium, C = low volume).

| Class | Model | MAPE | WAPE | RMSE | Series where it loses to naive | Series where it loses to best baseline |
|---|---|---:|---:|---:|---:|---:|
| A | **gradient_boosting** | 13.0% | **12.5%** | 60.0 | 0% | 0% |
| A | holt_winters | 19.8% | 20.1% | 118.1 | 0% | **22%** |
| A | seasonal_naive | 21.2% | 22.2% | 127.1 | 11% | n/a (baseline) |
| A | moving_average | 28.8% | 24.8% | 121.4 | 6% | n/a |
| A | naive | 37.2% | 31.3% | 159.0 | n/a | n/a |
| B | **gradient_boosting** | 15.1% | **14.0%** | 19.7 | 0% | 0% |
| B | holt_winters | 18.0% | 17.4% | 27.0 | 0% | 5% |
| B | seasonal_naive | 21.6% | 21.0% | 31.5 | 0% | n/a |
| B | moving_average | 29.7% | 24.4% | 34.4 | **14%** | n/a |
| B | naive | 38.4% | 31.2% | 45.8 | n/a | n/a |
| C | **gradient_boosting** | 29.8% | **22.5%** | 5.2 | 0% | 0% |
| C | holt_winters | 32.4% | 25.6% | 6.2 | 0% | 0% |
| C | moving_average | 43.6% | 31.4% | 7.5 | 3% | n/a |
| C | seasonal_naive | 39.3% | 32.6% | 8.0 | **17%** | n/a |
| C | naive | 57.2% | 40.3% | 9.6 | n/a | n/a |
| All | gradient_boosting | 21.7% | 13.6% | 31.4 | 0% | 0% |
| All | holt_winters | 25.4% | 19.8% | 59.7 | 0% | 7% |
| All | seasonal_naive | 30.0% | 22.7% | 64.7 | 11% | n/a |
| All | moving_average | 36.1% | 25.2% | 62.4 | 7% | n/a |
| All | naive | 47.2% | 31.9% | 81.8 | n/a | n/a |

MAPE excludes zero-demand days (undefined), so WAPE is the headline metric. Winner per class (chosen from these results, not by
assumption): **gradient boosting for A, B and C**. Full table: `powerbi/data/backtest_results.csv`.

**Where models lose** (this is the point of reporting per-series losses):

* A model beating the naive baseline *on average* does not mean it wins on every series. `seasonal_naive` is worse than plain `naive`
  on 17% of class-C series and 11% of class-A series. `moving_average` is worse than `naive` on 14% of class-B series.
* Against the *best of the three baselines* on each series, Holt-Winters loses on 22% of class-A series (its trend/seasonality
  fit is thrown off by promo spikes it cannot see). Gradient boosting never loses to the best baseline on any series in this run.
* `naive` is a deliberately weak baseline for weekly-seasonal data; the number that matters is the gap to `seasonal_naive`:
  gradient boosting improves WAPE from 22.7% to 13.6% overall.

**Caveats that flatter the winner, stated plainly:** gradient boosting is given the promo flag as a feature (it assumes the promo
calendar is known in advance; the baselines and Holt-Winters cannot use it), and the synthetic generator is built from exactly the
structure (weekly cycle, promo uplift, annual cycle) that lag/calendar features capture. Real demand is messier; do not read
13.6% WAPE as a real-world expectation. For the future 28 days the promo flag is assumed 0.

### Validation against approved calculations

`reference/` holds hand-computed values (arithmetic written out in each row):

* 14 single-formula cases in `approved_calculations.csv` (days of cover, safety stock, utilization, stockout risk).
* A hand-designed fixture (1 plant, 4 SKUs, 28 days, 1 line, with bad rows on purpose) pushed through the real Spark pipeline,
  compared with 30 expected values in `fixture_expected.csv` (on-hand, days of cover, safety stock, reorder point, risk,
  utilization, quarantine counts).

**All 44 comparisons match.** Tolerance: counts and quantities exact (0); ratios `1e-9` (`1e-12` for utilization), see
`reference/README.md`.

### Reconciliation report (pipeline vs source)

Produced by `validation/reconcile.py` with pandas, independently of Spark (`reports/reconciliation.md`):

| Check | Source | Pipeline | Quarantined | Unexplained variance | OK |
|---|---:|---:|---:|---:|:--:|
| rows: demand_daily | 82,528 | 80,556 | 1,972 | 0 | yes |
| rows: machine_capacity | 9,864 | 9,834 | 30 | 0 | yes |
| rows: inventory_movements | 85,992 | 84,639 | 1,353 | 0 | yes |
| demand units (total) | 337,209,758 | 9,108,890 | 328,100,868 | 0 | yes |
| inventory net movement (units) | -66,456 | -34,994 | -31,462 | 0 | yes |
| capacity run_hours | 92,217.04 | 91,631.91 | 585.13 | 0 | yes |
| inventory on_hand (gold vs pandas recompute) | 168,305 | 168,305 | 0 | 0 | yes |
| avg daily demand 28d (gold vs pandas recompute) | 8,732.25 | 8,732.25 | 0 | 0 | yes |

How to read the variance: the raw demand total (337 M units) is dominated by 328 M units in the 328 injected rows with the
absurd value 999,999 (`units_out_of_range`); they are quarantined, so the gold total is 9.1 M. Every source row and unit is
accounted for as either "in gold" or "in quarantine with a reason". Quarantined units by reason are in
`reports/reconciliation.json` (e.g. negative_units -7,633 units, duplicates 39,477 units). One thing the reconciliation cannot do
is restore the true value of a demand row that was corrupted in place: those days are simply missing from gold (the forecasting
step fills such a day with the value from 7 days earlier).

Quarantine breakdown (rows): demand duplicate 325, invalid date 334, negative 329, null 328, out of range 328, unknown SKU 328;
movements duplicate 338, invalid type 339, null quantity 338, unknown plant 338; capacity negative hours 15, run > available 15.

### Test counts

| Suite | Count | Result |
|---|---:|---|
| pytest (generator, each pipeline stage, quarantine rules, forecast metrics and models, leakage, reference values, reconciliation, API, Excel incl. LibreOffice recalculation, Delta, notebooks, Power BI exports) | 50 | all passed (3 min 34 s) |
| Vitest + React Testing Library (loading, success, empty, error + retry, partial failure, filters) | 7 | all passed |
| Frontend production build (`tsc --noEmit && vite build`) | n/a | succeeds |

Notable tests: the forecast test that tampers with post-origin data and asserts forecasts do not change (no leakage); the test
that the pipeline recovers the *true* on-hand quantity from the dirty feed (generator is its own ground truth); the Excel test
that recalculates the workbook with headless LibreOffice and compares days of cover, reorder point and risk with the pipeline.

## Running it

```bash
python -m venv .venv && source .venv/bin/activate        # Python 3.10+; Java 17 needed for Spark
pip install -r requirements-dev.txt
python scripts/run_all.py                                 # generate -> Spark -> forecast -> reconcile -> SQLite + Power BI exports
python -m pytest
uvicorn aapurti.api.main:app --app-dir src --port 8000    # API (serves frontend/dist if built)
cd frontend && npm ci && npm run dev                      # dashboard on :5173, proxies /api to :8000
```

`python -m aapurti.pipeline.run --format delta` writes Delta tables (needs `delta-spark`, in `requirements-dev.txt`; the Delta jars
are downloaded from Maven on first use).

API: `GET /api/kpis`, `/api/forecast?sku_id=&plant_id=`, `/api/inventory/risk`, `/api/capacity`, `/api/data-quality`,
`/api/backtest`, `/api/filters`, `/api/health`, and `GET /export.xlsx`. OpenAPI docs at `/docs`.

**Emissions and on-demand ML forecast**

- `GET /api/emissions?days=90&transport_km=400&plant_id=` returns an *illustrative* kg CO2e estimate per category (production + transport) from the synthetic demand. The emission factors are placeholders in `src/aapurti/emissions.py`, not audited values, so treat it as a demonstration of the calculation and API shape.
- `POST /api/forecast/jobs?sku_id=&plant_id=&horizon=14` starts a background job that fits a scikit-learn gradient-boosting model on that series and returns `202` with a job id; poll `GET /api/forecast/jobs/{id}` for `running`, `done` (forecast plus a seasonal-naive baseline) or `failed`. Jobs are held in process memory (capped at 200), so they do not survive a restart or span multiple workers.
- Tests: `tests/test_emissions_and_jobs.py`.

### Excel output

`/export.xlsx` returns a workbook with a Summary sheet, one sheet per plant, real formulas (days of cover, reorder point, risk,
variance, variance %, all totals, COUNTIF/SUMIF pivot-style matrices), and conditional formatting (risk colours, a colour scale on
days of cover, flagged variance). Hard-coded inputs are limited to pipeline outputs (on-hand, demand, lead time, safety stock,
forecast, actual).

### Databricks

`databricks/*.py` are Databricks source-format notebooks (`# COMMAND ----------` cells) that call the same tested modules
(`00_setup` ... `05_validate`). A test checks they parse and that every `aapurti` import resolves. The author has imported and run them on a
Databricks workspace (reported by the author; no run logs or screenshots are committed, and the benchmark numbers above are from the
local Spark run, not Databricks). Delta is the default format in the notebooks.

### Power BI

`powerbi/` has the star-schema CSVs (`powerbi/data/`), `DATA_MODEL.md`, `measures.dax` and step-by-step build instructions. The author has loaded the exports and
built a report in Power BI Desktop (reported by the author; the `.pbix` is not committed). A test also checks that the exports have valid keys and that every
column `measures.dax` references exists in the exports; the DAX is exercised only in that Power BI Desktop run.

## Partner data intake (multi-format supplier feeds)

`src/aapurti/intake/` takes shipment files from several **partners** (suppliers), each in its own shape, and turns them into one validated schema. Bad rows go to a quarantine with a reason, and every run writes a per-partner data-quality report. It's plain pandas (no Spark). The sample files are **SYNTHETIC**, generated by `scripts/make_partner_samples.py` with deliberately injected defects.

| Partner (fictional) | Format | Detected automatically | Rows read | Clean | Quarantined | Quarantine rate |
|---|---|---|---:|---:|---:|---:|
| northwind (SUP01) | csv | encoding=utf-8-sig, delimiter=, | 220 | 190 | 30 | 13.6% |
| rheinwerk (SUP02) | csv | encoding=cp1252, delimiter=; | 180 | 164 | 16 | 8.9% |
| bayline (SUP03) | csv | encoding=utf-16, delimiter=| | 160 | 140 | 20 | 12.5% |
| deccan (SUP04) | xlsx | header_rows=[2, 3] | 150 | 131 | 19 | 12.7% |
| kaveri (SUP05) | json | records=60 | 146 | 127 | 19 | 13.0% |
| **Total** | | | **856** | **752** | **104** | **12.2%** |

What each format exercises: a UTF-8 BOM; a cp1252 / semicolon / `DD.MM.YYYY` / decimal-comma export with German headers; a UTF-16 pipe-delimited dump whose currency appears only as a `₹` symbol; an Excel report with a title row, a two-row **merged** header, quantities in **cases of 12** and a totals row; and nested JSON (records → line items).

- **Mapping:** one `PartnerConfig` per partner in [`partners.py`](src/aapurti/intake/partners.py) (column map, date formats, decimal separator, unit multiplier, default currency). Adding a partner is configuration, not code.
- **Cleaning that is *not* rejection:** SKU/plant code normalisation (`s-8` → `S008`, `p1` → `P01`), thousands separators, currency aliases (`Rs`, `inr` → `INR`), currency taken from a price symbol, cases → units with price per unit.
- **Validation:** 20 rules ([`schema.py`](src/aapurti/intake/schema.py)): malformed rows (wrong field count), missing required fields, unparseable or out-of-range dates, non-numeric / non-integer / non-positive quantities, bad prices, unknown currency, unknown SKU or plant (checked against the `dim_*` master data), a SKU not supplied by that partner, and duplicates. The first failing rule wins, as in the Spark silver layer.
- **Outputs:** `data/partners/out/partner_shipments_clean.csv`, `quarantine.csv` (reason + raw row as JSON), and `quality_report.json` / [`quality_report.md`](data/partners/out/quality_report.md).
- **Tests:** [`tests/test_intake.py`](tests/test_intake.py) has 42 tests: one per format, one per failure type, and an end-to-end check that the quarantine equals the generator's `_injected_defects.json` **row for row** (104 of 104), with every row accounted for and the committed report matching a fresh run.

```bash
python scripts/make_partner_samples.py          # regenerate the SYNTHETIC partner files (seeded)
PYTHONPATH=src python -m aapurti.intake.pipeline
python -m pytest tests/test_intake.py
```

## SQL warehouse on a Hive metastore

`src/aapurti/pipeline/warehouse.py` loads the lake into a small star schema in a local Hive metastore (embedded Derby, no server):
`dim_sku` and `dim_plant` as Parquet tables and `fact_daily_demand` as a Parquet table **partitioned by month**
(`PARTITIONED BY (demand_month)`, one directory per month). Statistics are collected with `ANALYZE TABLE`.

```bash
python -m aapurti.pipeline.warehouse --lake data/lake --out data/warehouse
```

It runs three analytics queries in **Spark SQL**: top category per plant (`RANK()` over a window, with share of the plant's units),
month-over-month growth (`LAG`), and a trailing 7-day average (window frame). It also reads the physical plan to show that a
single-month query uses a partition filter instead of scanning every partition.

`tests/test_warehouse.py` checks every figure against an independent pandas calculation (row counts, partition per month, growth,
top category and share, rolling average, pruning). Limits: this is Spark's local Hive metastore on one machine, not a Hadoop or
Hive cluster, and not Redshift, Impala or EMR.

## Publishing and live demo

The repo is published at https://github.com/HxrshRaj/Aapurti and deployed on Render at https://aapurti.onrender.com
(checked: `/api/health`, `/api/kpis`, the dashboard page and `/export.xlsx` all return 200). The GitHub Actions workflow
(PySpark tests with Java, backend tests, frontend tests and build) passes on `main`. Deploy steps: Render > New > Blueprint >
pick the repo (`render.yaml` and the `Dockerfile` are included).

The committed `data/serving/aapurti.db` is what the demo serves; regenerate it with `python scripts/run_all.py`.
Render's free plan sleeps when idle, so the first request after a pause is slow.

## Honest limits

* **Benchmarks are from local Spark, not a Databricks cluster.** All timings and results above ran on one machine in `local[*]`
  mode. The notebooks were run on Databricks separately, with no cluster-scale benchmark.
* **Delta Lake:** works locally behind `--format delta` (one test runs the fixture through it with `delta-spark` 3.2.1). The
  default and the numbers above use Parquet. Nothing here exercises Delta features such as MERGE, time travel or OPTIMIZE.
* **Power BI:** built by the author in Power BI Desktop, but no `.pbix` or screenshots are committed, so it can't be verified from this repo.
* **Synthetic data only.** Generated from the same structure the models learn, so accuracy is optimistic. Quarantine reasons are
  injected, not discovered.
* **Not production scale.** About 82k demand rows, 86k movements, 75 series. Run times are for this size on a laptop; no claim
  is made about large clusters. No streaming, no orchestration, no authentication on the API, no incremental loads.
* **Single inventory snapshot.** Inventory is a position as of 2025-12-31, not a history, so there is no inventory trend.
* **Forecast scope.** Daily SKU-plant demand, 28-day horizon, promo calendar assumed known for backtests and absent for the future
  window. Holt-Winters uses a weekly cycle only (annual seasonality is learned only by gradient boosting through calendar features).
* **Wall-clock numbers are from a WSL2 laptop** with the repo on a mounted Windows drive; the forecasting step ranged from 203 s to
  483 s across runs depending on machine load.
