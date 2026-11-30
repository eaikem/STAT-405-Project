#!/bin/sh
set -eu
umask 077
stage="$1"
task_output="$2"
term="${3:-}"
started=$(date +%s)
tar -xzf r_libs.tar.gz
export GRAPH1_R_LIBRARY="$PWD/r_libs"
export R_LIBS_USER="$PWD/r_libs"
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
if [ "$stage" = test ]; then
  Rscript --vanilla run_logistic_model.R test "$term" "$task_output"
else
  Rscript --vanilla run_logistic_model.R "$stage" "$task_output"
fi
ended=$(date +%s)
meta_output="$task_output"
if [ "$stage" = fit ]; then meta_output="$task_output/aggregate"; fi
printf 'stage,start_epoch,end_epoch,hostname\n%s,%s,%s,%s\n' "$stage" "$started" "$ended" "$(hostname)" > "$meta_output/task_timing.csv"
sha256sum ./*.R hdd_models.json age_spline_basis.json > "$meta_output/code_and_config_sha256.txt"
if [ "$stage" = fit ]; then sha256sum cohort.csv.gz > "$meta_output/cohort_sha256.txt"; fi
if [ "$stage" = test ]; then sha256sum fit_state.rds > "$meta_output/fit_state_sha256.txt"; fi
