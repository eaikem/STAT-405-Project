#!/bin/sh
set -eu
umask 077
python3 -m pip install --disable-pip-version-check --no-cache-dir --target python_packages -r requirements.txt
export PYTHONPATH="$PWD/python_packages${PYTHONPATH:+:$PYTHONPATH}"
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
python3 clean_daily_records.py "$1" --start 2026-04-01 --end 2026-06-30 --output-dir "$2"
sha256sum clean_daily_records.py > "$2/aggregate/code_sha256.txt"
python3 -m pip freeze --path python_packages > "$2/aggregate/package_versions.txt"
