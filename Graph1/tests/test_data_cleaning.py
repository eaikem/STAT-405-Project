"""Small fictional fixtures only; never reads study data."""
import csv
import datetime as dt
import io
import tempfile
import zipfile
from pathlib import Path
import pandas as pd
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from clean_daily_records import audit, CORE, SMART


def write_zip(path, days):
    with zipfile.ZipFile(path, "w") as zf:
        for day, rows in days.items():
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow(CORE+SMART+["unused_column"])
            writer.writerows(rows)
            zf.writestr(day+".csv", text.getvalue())


def row(day, serial, failure=0, model="HDD A", capacity="1000", feature="0", extra="x"):
    return [day, serial, model, capacity, str(failure), feature, "100", "30", "0", "0", extra]


with tempfile.TemporaryDirectory(prefix="graph1-quarter-test-") as temporary:
    root = Path(temporary)
    days = {}
    for i in range(4):
        day = f"2026-04-{i+1:02d}"
        rows = [row(day, "A"), row(day, "D", int(i == 0)), row(day, "E", "bad" if i == 1 else int(i == 2)),
                row(day, "F", model="HDD B" if i == 2 else "HDD A"), row(day, "G"), row(day, "H"),
                row(day, "I", feature="NA" if i == 0 else "100"), row(day, "J", feature="-1"),
                row(day, "K", model=""), row(day, "L", capacity="NaN"),
                row(day, "M", int(i in (1, 2))), row(day if i != 1 else "2026-05-01", "N")]
        if i != 1:
            rows.append(row(day, "B", int(i == 2)))
        if i != 3:
            rows.append(row(day, "C"))
        if i == 0:
            rows.append(row(day, "G"))  # truly exact duplicate
        if i == 2:
            rows.append(row(day, "H", extra="changed"))  # full-row conflict outside usecols
        days[day] = rows
    source = root/"fixture.zip"
    write_zip(source, days)
    result = audit(source, dt.date(2026, 4, 1), dt.date(2026, 4, 4), root/"result")
    frame = pd.read_csv(root/"result/private/cohort.csv.gz").set_index("serial_number")
    assert frame.loc["A", "y"] == 0
    assert frame.loc["B", "y"] == 1  # missing day before observed event does not erase event
    assert pd.isna(frame.loc["C", "y"])  # incomplete nonfailure follow-up remains unknown
    for serial in ("D", "E", "F", "H", "K", "L", "N"):
        assert pd.isna(frame.loc[serial, "y"]), serial
    assert frame.loc["G", "y"] == 0
    assert frame.loc["I", "y"] == 0 and pd.isna(frame.loc["I", "smart_5_raw"])
    assert frame.loc["I", "complete_four_raw"] == 0  # no future backfill
    assert frame.loc["J", "complete_four_raw"] == 0  # negative is invalid for fitting
    assert frame.loc["M", "y"] == 1
    assert result["diagnostics"]["exact_duplicate_extra_rows"] == 1
    assert result["diagnostics"]["conflicting_duplicate_extra_rows"] == 1
    assert result["unique_failed_drives"] == 4  # B,D,E,M; repeated flags remain one drive
    assert result["diagnostics"]["row_date_mismatch_or_missing"] == 1
    assert result["diagnostics"]["retained_rows"] == sum(g["rows"] for g in result["by_model"].values())
    for g in result["by_model"].values():
        for f in g["features"].values():
            assert f["missing"]+f["non_numeric_or_nonfinite"]+f["zero"]+f["positive"]+f["negative"] == g["rows"]

    # Exercise the 64-bit boundary and the full 90-day future follow-up rule.
    long_days = {}
    for i in range(91):
        day = str(dt.date(2026, 4, 1)+dt.timedelta(days=i))
        long_days[day] = [row(day, "complete"), row(day, "last_day_event", int(i == 90))]
        if i != 70:
            long_days[day].append(row(day, "one_gap"))
    write_zip(root/"long.zip", long_days)
    long_result = audit(root/"long.zip", dt.date(2026, 4, 1), dt.date(2026, 6, 30), root/"long_result")
    long_frame = pd.read_csv(root/"long_result/private/cohort.csv.gz").set_index("serial_number")
    assert long_frame.loc["complete", "y"] == 0
    assert long_frame.loc["complete", "observed_days"] == 91
    assert long_frame.loc["last_day_event", "y"] == 1
    assert pd.isna(long_frame.loc["one_gap", "y"])
    assert long_result["scope"]["files_read"] == 91
print("PASS: outcome windows, missing follow-up, duplicates/conflicts, no backfill, invalid fields, 64-bit masks, and aggregate counts")
