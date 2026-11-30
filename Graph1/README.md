# Graph1: SMART Indicators and HDD Failure

This analysis uses **Backblaze 2026 Q2**. The final cohort contains 317,590 HDDs, 1,207 reported failures, and 45 drive models. It fits one Firth logistic model with five baseline SMART indicators, HDD model adjustment, and a SMART5 × SMART197 interaction.

## Files

| Path | Purpose |
| --- | --- |
| `graph1_report.qmd` | Editable English report, model notation, heatmap, odds ratios, and five test runtimes. |
| `scripts/clean_daily_records.py` | Audit daily records, resolve duplicates, and construct baseline outcomes. |
| `scripts/run_logistic_model.R` | Apply HDD and complete-case filters, fit the model, run PLR tests, and combine results. |
| `scripts/model_helpers.R` | Shared transformations, fitting checks, and conditional OR calculations. |
| `scripts/create_chtc_workflow.py` | Generate cleaning, runtime-setup, and parallel-analysis submissions. |
| `scripts/summarize_job_resources.py` | Calculate observed runtimes and overlap from CHTC records. |
| `scripts/validate_model_results.R` | Check aggregate results and recompute OR confidence intervals. |
| `chtc/` | Worker scripts for data cleaning, R setup, and model jobs. |
| `config/` | Data source, HDD inclusion list, and fixed age-spline transformation. |
| `results/` | Aggregate results and execution records from the completed analysis. |
| `reference/` | Serial results used to verify the parallel calculation. |
| `figures/` | Vector SVG and 600 dpi PNG heatmaps. |
| `tests/` | Synthetic cleaning and cross-process PLR checks. |

Raw daily data, drive-level cohorts, and fitted model objects are not included.

## Render the report

Install R and Quarto, then run from `Graph1/`:

```sh
Rscript -e 'install.packages(c("jsonlite", "ggplot2", "knitr", "svglite", "ragg"))'
quarto render graph1_report.qmd
```

Rendering uses the included aggregate results and regenerates both heatmap formats.

## Data cleaning

The archive URL is recorded in `config/data_source.json`. Keep the downloaded ZIP on CHTC staging or another data volume. The cleaner reads daily CSV files directly from the archive.

Each drive contributes April 1 predictor values. A future reported failure gives `Y = 1`; `Y = 0` requires valid no-failure records on every day from April 2 through June 30. Unresolved outcomes and integrity conflicts are excluded. The model script then selects eligible HDDs and removes rows with missing, nonfinite, or negative values among the five baseline predictors. Valid zeros remain; there is no imputation or future-value backfill.

For a local cleaning run:

```sh
python3 -m pip install -r requirements.txt
python3 scripts/clean_daily_records.py /path/to/data_Q2_2026.zip --output-dir runs/cleaned
```

The output includes `aggregate/model_missingness.csv`, `aggregate/quarter_audit.json`, and `private/cohort.csv.gz`. The cohort retains audit flags; the final complete-case filter is applied during model fitting.

## Run on CHTC

Run these commands from `Graph1/` on the submit host. Replace input paths with your files; submission paths must have no spaces. Compute-intensive work runs on workers.

1. Generate and submit the cleaning job:

   ```sh
   python3 scripts/create_chtc_workflow.py clean --archive /staging/your-group/data_Q2_2026.zip --run-dir runs/clean
   (cd runs/clean && condor_submit clean.sub)
   ```

2. Prepare R packages once, or reuse an existing `r_libs.tar.gz` from the same container and package version:

   ```sh
   python3 scripts/create_chtc_workflow.py runtime --run-dir runs/setup
   (cd runs/setup && condor_submit runtime.sub)
   ```

   The model uses `rocker/r-ver:4.5.1` and logistf 1.26.1. Setup checks this logistf version; the recorded analysis package versions are in `results/session_info.txt`.

3. After cleaning and setup finish successfully, submit the model DAG:

   ```sh
   python3 scripts/create_chtc_workflow.py model --cohort runs/clean/cleaned/private/cohort.csv.gz --r-library runs/setup/runtime/r_libs.tar.gz --run-dir runs/model
   (cd runs/model && condor_submit_dag graph1_parallel.dag)
   ```

   The DAG runs one fit, five independent PLR tests, then one merge. SMART5 and SMART197 each test their main coefficient and shared interaction jointly; BH correction is applied after gathering all five p-values. Assertions verify the fixed 2026 Q2 cohort and agreement with the included reference results.

4. After all seven jobs finish, replace `DAG_ID` below with the ID printed by `condor_submit_dag`:

   ```sh
   condor_history -constraint 'DAGManJobId == DAG_ID' -json > runs/model/condor_history.json
   python3 scripts/summarize_job_resources.py --run-dir runs/model
   Rscript scripts/validate_model_results.R runs/model/results
   ```

   Summaries are written to `runs/model/results/`. Each test executes once; the median is calculated across the five observed job runtimes. These are not repeated simulations or a measured serial-to-parallel speedup.

The committed `results/` and report describe the completed November 30 analysis (DAGMan job 26469.0); a new run has its own execution records. The packaged scripts preserve that analysis with portable paths and descriptive filenames.

## Validate locally

Install the Python requirements and R packages `logistf` (1.26.1) and `jsonlite`, then run:

```sh
python3 tests/test_data_cleaning.py
Rscript tests/test_parallel_tests.R
Rscript scripts/validate_model_results.R results
```

The tests use fictional data. They check missing outcomes, duplicates, valid zeros, cross-process model serialization, and agreement of all five PLR tests. Set `GRAPH1_R_LIBRARY` when using a custom R package library.
