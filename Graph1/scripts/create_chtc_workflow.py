#!/usr/bin/env python3
"""Generate CHTC submissions for cleaning, R setup, or parallel analysis."""
import argparse
from pathlib import Path

TERMS = ["smart5_nonzero", "age_basis", "temperature_5c", "smart197_nonzero", "smart198_nonzero"]


def safe_path(value):
    path = Path(value).expanduser().resolve()
    if any(c.isspace() or c in ',\"$' for c in str(path)):
        raise ValueError("Submission paths must not contain whitespace, commas, quotes, or dollar signs.")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["clean", "runtime", "model"])
    parser.add_argument("--project-dir", type=safe_path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--run-dir", type=safe_path, required=True)
    parser.add_argument("--archive", type=safe_path)
    parser.add_argument("--cohort", type=safe_path)
    parser.add_argument("--r-library", type=safe_path)
    args = parser.parse_args()
    project, run = safe_path(args.project_dir), args.run_dir
    for name in (["archive"] if args.stage == "clean" else ["cohort", "r_library"] if args.stage == "model" else []):
        path = getattr(args, name)
        if path is None or not path.is_file():
            parser.error(f"--{name.replace('_', '-')} must name an existing file.")
    if args.stage == "model":
        if args.cohort.name != "cohort.csv.gz" or args.r_library.name != "r_libs.tar.gz":
            parser.error("Use the generated filenames cohort.csv.gz and r_libs.tar.gz.")
    if run.exists() and any(run.iterdir()):
        parser.error("--run-dir must be empty or new.")
    (run / "logs").mkdir(parents=True, exist_ok=True)

    def submission(name, executable, arguments, inputs, output, image="rocker/r-ver:4.5.1", memory="4GB", disk="1GB", extra=""):
        text = f'''initialdir = {run}
universe = container
container_image = docker://{image}
executable = {project / 'chtc' / executable}
arguments = {arguments}
should_transfer_files = YES
when_to_transfer_output = ON_EXIT
transfer_input_files = {', '.join(map(str, inputs))}
transfer_output_files = {output}
request_cpus = 1
request_memory = {memory}
request_disk = {disk}
log = logs/{name}_$(Cluster)_$(Process).log
output = logs/{name}_$(Cluster)_$(Process).out
error = logs/{name}_$(Cluster)_$(Process).err
+Graph1Stage = "{name}"
on_exit_hold = (ExitBySignal == true) || (ExitCode != 0)
{extra}queue 1
'''
        (run / f"{name}.sub").write_text(text)

    if args.stage == "clean":
        archive = str(args.archive)
        staging = archive.startswith("/staging/")
        if staging:
            archive = "file://" + archive
        disk_gb = max(6, (args.archive.stat().st_size + 999_999_999) // 1_000_000_000 + 2)
        submission("clean", "run_cleaning_job.sh", f"{args.archive.name} cleaned",
                   [project / "scripts/clean_daily_records.py", project / "requirements.txt", archive],
                   "cleaned", image="python:3.11-slim-bookworm", disk=f"{disk_gb}GB",
                   extra="requirements = (TARGET.HasCHTCStaging == true)\n" if staging else "")
    elif args.stage == "runtime":
        submission("runtime", "prepare_r_runtime.sh", "runtime", [], "runtime", disk="4GB")
    else:
        common = [project / "scripts/model_helpers.R", project / "scripts/run_logistic_model.R",
                  project / "config/hdd_models.json", project / "config/age_spline_basis.json", args.r_library]
        submission("fit", "run_model_job.sh", "fit fit", common + [args.cohort], "fit")
        for term in TERMS:
            submission(f"test_{term}", "run_model_job.sh", f"test test_{term} {term}",
                       common + [run / "fit/private/fit_state.rds"], f"test_{term}")
        submission("merge", "run_model_job.sh", "merge results",
                   common + [run / "fit/aggregate", project / "reference"] + [run / f"test_{t}" for t in TERMS],
                   "results", memory="1GB")
        dag = ["JOB FIT fit.sub"] + [f"JOB T{i} test_{t}.sub" for i, t in enumerate(TERMS)]
        dag += ["JOB MERGE merge.sub", "PARENT FIT CHILD T0 T1 T2 T3 T4", "PARENT T0 T1 T2 T3 T4 CHILD MERGE"]
        (run / "graph1_parallel.dag").write_text("\n".join(dag) + "\n")
    print(f"Created {args.stage} submission files in {run}")


if __name__ == "__main__":
    main()
