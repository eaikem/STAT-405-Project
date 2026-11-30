#!/usr/bin/env python3
"""Audit daily records and construct the baseline follow-up cohort."""
import argparse
import csv
import datetime as dt
import gzip
import io
import json
import time
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

IDS = (5, 9, 194, 197, 198)
SMART = [f"smart_{x}_raw" for x in IDS]
FOUR = [x for x in SMART if x != "smart_197_raw"]
CORE = ["date", "serial_number", "model", "capacity_bytes", "failure"]
MARKERS = {"", "NA", "N/A", "NULL", "NONE", "NAN"}


def missing(series):
    return series.astype(str).str.strip().str.upper().isin(MARKERS)


def clean_numbers(series):
    return pd.to_numeric(series.mask(missing(series)), errors="coerce").astype(float)


def fresh_group():
    return {"rows": 0, "failure_rows": 0, "invalid_failure_rows": 0,
            "missing_model_rows": 0, "features": {x: {
                "missing": 0, "non_numeric_or_nonfinite": 0, "zero": 0,
                "positive": 0, "negative": 0, "minimum": None, "maximum": None,
                "absent_column_rows": 0,
            } for x in SMART}}


class Devices:
    def __init__(self):
        self.index = pd.Index([], dtype="object")
        self.model = np.array([], dtype=object)
        self.capacity = np.array([], dtype=object)
        self.seen_low = np.array([], dtype=np.uint64)
        self.seen_high = np.array([], dtype=np.uint64)
        self.observed_low = np.array([], dtype=np.uint64)
        self.observed_high = np.array([], dtype=np.uint64)
        self.failure_low = np.array([], dtype=np.uint64)
        self.failure_high = np.array([], dtype=np.uint64)
        self.conflict = np.array([], dtype=bool)
        self.model_changed = np.array([], dtype=bool)
        self.capacity_changed = np.array([], dtype=bool)
        self.invalid_failure = np.array([], dtype=bool)

    def update(self, data, offset, conflicts):
        serials = pd.Index(data["serial_number"])
        positions = self.index.get_indexer(serials)
        new = positions == -1
        nnew = int(new.sum())
        old_n = len(self.index)
        if nnew:
            self.index = self.index.append(serials[new])
            self.model = np.concatenate((self.model, data.loc[new, "model"].to_numpy(object)))
            self.capacity = np.concatenate((self.capacity, data.loc[new, "capacity_bytes"].to_numpy(object)))
            for name in ("seen_low", "seen_high", "observed_low", "observed_high", "failure_low", "failure_high"):
                setattr(self, name, np.concatenate((getattr(self, name), np.zeros(nnew, np.uint64))))
            for name in ("conflict", "model_changed", "capacity_changed", "invalid_failure"):
                setattr(self, name, np.concatenate((getattr(self, name), np.zeros(nnew, bool))))
            positions[new] = np.arange(old_n, old_n+nnew)
        flag = data["_failure"]
        valid = flag.isin([0, 1]).to_numpy()
        failed = (flag == 1).to_numpy()
        part = "low" if offset < 64 else "high"
        bit = np.uint64(1) << np.uint64(offset % 64)
        getattr(self, f"seen_{part}")[positions] |= bit
        getattr(self, f"observed_{part}")[positions[valid]] |= bit
        getattr(self, f"failure_{part}")[positions[failed]] |= bit
        self.invalid_failure[positions] |= ~valid
        self.model_changed[positions] |= self.model[positions] != data["model"].to_numpy()
        self.capacity_changed[positions] |= self.capacity[positions] != data["capacity_bytes"].to_numpy()
        if conflicts:
            indices = self.index.get_indexer(list(conflicts))
            self.conflict[indices[indices >= 0]] = True


def exact_duplicate_conflicts(zf, member, repeated_serials):
    """Only reread complete rows on dates where duplicate keys actually exist."""
    first, conflict = {}, set()
    exact, conflicting = 0, 0
    with zf.open(member) as raw:
        with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            headers = next(reader)
            si, di = headers.index("serial_number"), headers.index("date")
            for values in reader:
                if len(values) <= max(si, di) or values[si] not in repeated_serials:
                    continue
                key = (values[di], values[si])
                if key not in first:
                    first[key] = values
                elif first[key] == values:
                    exact += 1
                else:
                    conflicting += 1
                    conflict.add(values[si])
    return exact, conflicting, conflict


def audit(source, start, end, output):
    started = time.monotonic()
    n_days = (end-start).days+1
    if not 2 <= n_days <= 128:
        raise ValueError("The analysis window must contain 2–128 dates including baseline.")
    aggregate = output / "aggregate"
    private = output / "private"
    aggregate.mkdir(parents=True, exist_ok=False)
    private.mkdir(parents=True, exist_ok=False)
    expected_dates = [str(start+dt.timedelta(days=i)) for i in range(n_days)]
    devices = Devices()
    by_model = {}
    diagnostics = Counter()
    file_reports = []
    baseline = None
    original_failed_serials = set()
    all_conflict_serials = set()
    with zipfile.ZipFile(source) as zf:
        members = {}
        for entry in zf.infolist():
            name = Path(entry.filename).name
            if "__MACOSX" in Path(entry.filename).parts or not name.endswith(".csv"):
                continue
            day = name[:-4]
            if day in expected_dates:
                if day in members:
                    raise ValueError(f"Duplicate date-named CSVs for {day}; resolve archive ambiguity first.")
                members[day] = entry.filename
        absent_dates = sorted(set(expected_dates)-set(members))
        if str(start) not in members:
            raise ValueError("Baseline date CSV is absent.")
        for day, member in sorted(members.items()):
            offset = (dt.date.fromisoformat(day)-start).days
            with zf.open(member) as raw:
                with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                    header = next(csv.reader(stream))
            if len(header) != len(set(header)):
                raise ValueError(f"Duplicate CSV column names: {day}")
            absent_columns = sorted(set(CORE+SMART)-set(header))
            if any(x in absent_columns for x in CORE):
                raise ValueError(f"Required core columns missing in {day}: {absent_columns}")
            with zf.open(member) as raw:
                data = pd.read_csv(raw, usecols=lambda x: x in CORE+SMART,
                                   dtype=str, keep_default_na=False, na_filter=False)
            for name in SMART:
                if name not in data:
                    data[name] = ""
            original_rows = len(data)
            diagnostics["original_rows"] += original_rows
            data["_failure"] = clean_numbers(data["failure"])
            diagnostics["original_failure_rows"] += int((data["_failure"] == 1).sum())
            original_failed_serials.update(data.loc[(data["_failure"] == 1) & ~missing(data["serial_number"]), "serial_number"])
            date_wrong = data["date"] != day
            serial_missing = missing(data["serial_number"])
            diagnostics["row_date_mismatch_or_missing"] += int(date_wrong.sum())
            diagnostics["serial_missing_rows"] += int(serial_missing.sum())
            bad_key = date_wrong | serial_missing
            bad_serials = set(data.loc[bad_key & ~serial_missing, "serial_number"])
            # Rows without reliable date/serial keys do not enter state or model summaries.
            diagnostics["excluded_invalid_key_rows"] += int(bad_key.sum())
            data = data.loc[~bad_key].copy()
            repeated = data.duplicated(["date", "serial_number"], keep=False)
            exact = conflicting = 0
            conflict_serials = set()
            if repeated.any():
                exact, conflicting, conflict_serials = exact_duplicate_conflicts(
                    zf, member, set(data.loc[repeated, "serial_number"]))
            diagnostics["exact_duplicate_extra_rows"] += exact
            diagnostics["conflicting_duplicate_extra_rows"] += conflicting
            diagnostics["deduplicated_extra_rows"] += int(data.duplicated(["date", "serial_number"]).sum())
            data = data.drop_duplicates(["date", "serial_number"], keep="first").reset_index(drop=True)
            diagnostics["retained_rows"] += len(data)
            model_missing = missing(data["model"])
            capacity_num = clean_numbers(data["capacity_bytes"])
            capacity_invalid = ~np.isfinite(capacity_num) | (capacity_num <= 0)
            diagnostics["model_missing_rows"] += int(model_missing.sum())
            diagnostics["capacity_missing_or_invalid_rows"] += int(capacity_invalid.sum())
            diagnostics["failure_missing_rows"] += int(missing(data["failure"]).sum())
            diagnostics["failure_nonmissing_invalid_rows"] += int((~missing(data["failure"]) & ~data["_failure"].isin([0, 1])).sum())
            all_conflict_serials.update(conflict_serials | bad_serials)
            devices.update(data, offset, conflict_serials | bad_serials)
            if offset == 0:
                baseline = data.copy()
                baseline["_capacity_valid"] = ~capacity_invalid
                baseline["_model_valid"] = ~model_missing
            model_labels = data["model"].mask(model_missing, "[MISSING MODEL]")
            metrics = pd.DataFrame({"rows": np.ones(len(data), dtype=np.int64),
                                    "failure_rows": (data["_failure"] == 1).astype(np.int64),
                                    "invalid_failure_rows": (~data["_failure"].isin([0, 1])).astype(np.int64),
                                    "missing_model_rows": model_missing.astype(np.int64)})
            numbers = {}
            for name in SMART:
                m = missing(data[name])
                x = clean_numbers(data[name])
                finite = np.isfinite(x)
                numbers[name] = x.where(finite)
                metrics[f"{name}:missing"] = m.astype(np.int64)
                metrics[f"{name}:non_numeric_or_nonfinite"] = (~m & ~finite).astype(np.int64)
                metrics[f"{name}:zero"] = (finite & (x == 0)).astype(np.int64)
                metrics[f"{name}:positive"] = (finite & (x > 0)).astype(np.int64)
                metrics[f"{name}:negative"] = (finite & (x < 0)).astype(np.int64)
                metrics[f"{name}:absent_column_rows"] = int(name in absent_columns)
            grouped = metrics.groupby(model_labels, dropna=False).sum()
            numframe = pd.DataFrame(numbers)
            minima = numframe.groupby(model_labels, dropna=False).min()
            maxima = numframe.groupby(model_labels, dropna=False).max()
            for model, values in grouped.iterrows():
                if model not in by_model:
                    by_model[model] = fresh_group()
                group = by_model[model]
                for key in ("rows", "failure_rows", "invalid_failure_rows", "missing_model_rows"):
                    group[key] += int(values[key])
                for name in SMART:
                    f = group["features"][name]
                    for key in ("missing", "non_numeric_or_nonfinite", "zero", "positive", "negative", "absent_column_rows"):
                        f[key] += int(values[f"{name}:{key}"])
                    low, high = minima.loc[model, name], maxima.loc[model, name]
                    if pd.notna(low):
                        f["minimum"] = float(low) if f["minimum"] is None else min(f["minimum"], float(low))
                        f["maximum"] = float(high) if f["maximum"] is None else max(f["maximum"], float(high))
            file_reports.append({"date": day, "member": member, "columns": header,
                                 "missing_expected_columns": absent_columns,
                                 "original_rows": original_rows, "retained_rows": len(data),
                                 "failure_rows": int((data["_failure"] == 1).sum()),
                                 "invalid_key_rows": int(bad_key.sum()),
                                 "exact_duplicate_extra_rows": exact,
                                 "conflicting_duplicate_extra_rows": conflicting})
            print(f"{day}: {len(data):,} retained rows", flush=True)
    assert baseline is not None
    # A malformed row may precede this device's first retained row.
    conflict_indices = devices.index.get_indexer(list(all_conflict_serials))
    devices.conflict[conflict_indices[conflict_indices >= 0]] = True
    if diagnostics["retained_rows"] != sum(x["rows"] for x in by_model.values()):
        raise AssertionError("Model counts do not reconcile.")
    indices = devices.index.get_indexer(baseline["serial_number"])
    # Baseline day is excluded from the future response window.
    target_low = np.uint64((1 << min(n_days, 64))-1) ^ np.uint64(1)
    target_high = np.uint64((1 << max(n_days-64, 0))-1)
    future_failed = (((devices.failure_low[indices] & target_low) != 0)
                     | ((devices.failure_high[indices] & target_high) != 0))
    complete_followup = (((devices.observed_low[indices] & target_low) == target_low)
                         & ((devices.observed_high[indices] & target_high) == target_high))
    integrity_bad = devices.conflict[indices] | devices.model_changed[indices] | devices.capacity_changed[indices] | devices.invalid_failure[indices]
    baseline_eligible = (baseline["_failure"] == 0).to_numpy() & baseline["_capacity_valid"].to_numpy() & baseline["_model_valid"].to_numpy()
    y = np.full(len(baseline), np.nan)
    y[baseline_eligible & ~integrity_bad & future_failed] = 1
    y[baseline_eligible & ~integrity_bad & ~future_failed & complete_followup] = 0
    cohort = baseline[CORE+SMART].copy()
    cohort["baseline_date"] = str(start)
    cohort["followup_end"] = str(end)
    cohort["baseline_eligible"] = baseline_eligible.astype(int)
    cohort["integrity_excluded"] = integrity_bad.astype(int)
    cohort["future_failure_observed"] = future_failed.astype(int)
    cohort["complete_followup"] = complete_followup.astype(int)
    cohort["y"] = pd.Series(y).astype("Int64")
    cohort["observed_days"] = [int(int(a).bit_count()+int(b).bit_count()) for a, b in zip(devices.observed_low[indices], devices.observed_high[indices])]
    cohort["observed_mask_low"] = devices.observed_low[indices]
    cohort["observed_mask_high"] = devices.observed_high[indices]
    numeric_raw = pd.DataFrame({x: clean_numbers(cohort[x]) for x in SMART})
    numeric_ok = np.isfinite(numeric_raw) & (numeric_raw >= 0)
    cohort["complete_four_raw"] = numeric_ok[FOUR].all(axis=1).astype(int)
    cohort["complete_five_raw"] = numeric_ok[SMART].all(axis=1).astype(int)
    reasons = np.full(len(cohort), "", dtype=object)
    reasons[~baseline_eligible] = "baseline_failure_or_invalid_core"
    reasons[baseline_eligible & integrity_bad] = "conflicting_record_or_model_capacity_change_or_invalid_failure"
    reasons[baseline_eligible & ~integrity_bad & ~future_failed & ~complete_followup] = "incomplete_followup_without_observed_failure"
    cohort["outcome_exclusion_reason"] = reasons
    cohort.to_csv(private / "cohort.csv.gz", index=False, compression="gzip")

    def cohort_summary(frame):
        result = {"baseline_rows": len(frame), "baseline_eligible": int(frame["baseline_eligible"].sum()),
                  "y_1": int((frame["y"] == 1).sum()), "y_0": int((frame["y"] == 0).sum()),
                  "y_unknown_or_excluded": int(frame["y"].isna().sum()),
                  "exclusion_reasons": {str(k): int(v) for k, v in frame.loc[frame["y"].isna(), "outcome_exclusion_reason"].value_counts().items()}}
        eligible = frame["y"].notna()
        for label in ("four", "five"):
            usable = eligible & (frame[f"complete_{label}_raw"] == 1)
            result[f"complete_{label}_labeled"] = int(usable.sum())
            result[f"complete_{label}_events"] = int((usable & (frame["y"] == 1)).sum())
        # Baseline comparisons are restricted to labeled, baseline-eligible rows.
        pair = pd.DataFrame({x: clean_numbers(frame.loc[eligible, x]) for x in ("smart_197_raw", "smart_198_raw")})
        good = np.isfinite(pair).all(axis=1) & (pair >= 0).all(axis=1)
        pair = pair.loc[good] > 0
        result["baseline_197_198_binary"] = {f"{a}{b}": int(((pair.iloc[:, 0] == bool(a)) & (pair.iloc[:, 1] == bool(b))).sum()) for a in (0, 1) for b in (0, 1)}
        return result

    baseline_by_model = {str(model): cohort_summary(frame) for model, frame in cohort.groupby("model", dropna=False)}
    first_models = pd.Series(devices.model)
    first_models = first_models.mask(missing(first_models), "[MISSING MODEL]").to_numpy()
    unique_first_model = Counter(first_models)
    failed = (devices.failure_low != 0) | (devices.failure_high != 0)
    unique_failed_first_model = Counter(first_models[failed])
    for model, group in by_model.items():
        group["unique_drives_attributed_to_first_model"] = int(unique_first_model.get(model, 0))
        group["unique_failed_drives_attributed_to_first_model"] = int(unique_failed_first_model.get(model, 0))
    summary = {"scope": {"start": str(start), "end": str(end), "expected_dates": n_days,
                          "files_read": len(file_reports), "missing_dates": absent_dates,
                          "source": str(source), "baseline": str(start),
                          "outcome_window": [str(start+dt.timedelta(days=1)), str(end)]},
               "diagnostics": dict(diagnostics), "files": file_reports,
               "unique_drives": len(devices.index), "unique_failed_drives": int(failed.sum()),
               "original_unique_failed_serials": len(original_failed_serials),
               "model_changes": int(devices.model_changed.sum()),
               "capacity_changes": int(devices.capacity_changed.sum()),
               "conflicting_or_bad_date_devices": int(devices.conflict.sum()),
               "invalid_failure_devices": int(devices.invalid_failure.sum()),
               "by_model": by_model, "cohort": cohort_summary(cohort),
               "baseline_by_model": baseline_by_model,
               "elapsed_seconds": round(time.monotonic()-started, 3),
               "notes": ["Raw archive is unchanged; audit aggregates exclude invalid date/serial keys and extra duplicate keys.",
                         "Exact duplicates are compared on all original CSV columns; conflicting duplicates retain first row for descriptive audits and exclude the device from labeled cohort.",
                         "Distinct-drive model counts are attributed to the first retained model; model changes are reported and excluded from labeled cohort.",
                         "Y=0 requires every future calendar day observed with a valid failure flag. Missing/invalid follow-up is never automatically a nonfailure.",
                         "Y=1 requires a reported future failure and no baseline failure or integrity exclusion; earlier missing days do not erase an observed event.",
                         "All predictors come from baseline, with no future backfill. Cohort is not yet restricted to HDD or selected models.",
                         "Complete-four excludes SMART197; completeness requires finite nonnegative raw measurements, not validated manufacturer-specific units.",
                         "Device-level cohort output is stored separately from aggregate summaries."]}
    (aggregate / "quarter_audit.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n")
    rows = []
    for model, group in by_model.items():
        for indicator, values in group["features"].items():
            rows.append({"model": model, "indicator": indicator, "rows": group["rows"],
                         "failure_rows": group["failure_rows"], **values,
                         "missing_fraction": values["missing"]/group["rows"]})
    pd.DataFrame(rows).to_csv(aggregate / "model_missingness.csv", index=False)
    pd.DataFrame([{"model": model, **{k: v for k, v in values.items() if not isinstance(v, dict)}}
                  for model, values in baseline_by_model.items()]).to_csv(aggregate / "baseline_model_counts.csv", index=False)
    print(json.dumps({"retained_rows": diagnostics["retained_rows"], "cohort": summary["cohort"], "elapsed_seconds": summary["elapsed_seconds"]}), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--start", type=dt.date.fromisoformat, default=dt.date(2026, 4, 1))
    parser.add_argument("--end", type=dt.date.fromisoformat, default=dt.date(2026, 6, 30))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    audit(args.zip, args.start, args.end, args.output_dir)


if __name__ == "__main__":
    main()
