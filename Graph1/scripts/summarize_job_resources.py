"""Summarize completed Condor history plus worker timestamps, without private data."""
from pathlib import Path
import argparse
import csv,json,statistics
parser=argparse.ArgumentParser()
parser.add_argument("--run-dir", type=Path, required=True)
base=parser.parse_args().run_dir.resolve()
jobs=json.loads((base/'condor_history.json').read_text())
jobs=[j for j in jobs if j.get('Graph1Stage')]
assert len(jobs)==7 and len({j['Graph1Stage'] for j in jobs})==7
rows=[]
for j in jobs:
    assert j.get('ExitCode')==0 and j['JobStatus']==4 and not j.get('ExitBySignal',False),j['Graph1Stage']
    stage=j['Graph1Stage']; folder=base/('fit/aggregate' if stage=='fit' else 'results' if stage=='merge' else stage)
    with (folder/'task_timing.csv').open() as f:t=next(csv.DictReader(f))
    rows.append(dict(stage=stage,job=f"{j['ClusterId']}.{j['ProcId']}",exit_code=j['ExitCode'],
        wall_seconds=j.get('RemoteWallClockTime'),memory_MB=j.get('MemoryUsage'),disk_KB=j.get('DiskUsage'),
        task_start_epoch=int(t['start_epoch']),task_end_epoch=int(t['end_epoch'])))
order=['fit','test_smart5_nonzero','test_age_basis','test_temperature_5c','test_smart197_nonzero','test_smart198_nonzero','merge']
rows.sort(key=lambda r:order.index(r['stage']))
tests=[r for r in rows if r['stage'].startswith('test_')]
events=sorted([(r['task_start_epoch'],1) for r in tests]+[(r['task_end_epoch'],-1) for r in tests])
active=peak=0;last=None;overlap_seconds=0
for time,change in events:
    if last is not None and active>=2:overlap_seconds+=time-last
    active+=change;peak=max(peak,active);last=time
assert peak>=2 and overlap_seconds>0,'No actual test overlap: do not claim observed parallel execution'
summary=dict(status='passed',analysis_jobs=7,dagman_jobs=1,parallel_tests=5,
    peak_simultaneous_test_tasks=peak,seconds_with_at_least_two_tests_running=overlap_seconds,
    all_five_overlap_seconds=max(0,min(r['task_end_epoch'] for r in tests)-max(r['task_start_epoch'] for r in tests)),
    test_worker_span_seconds=max(r['task_end_epoch'] for r in tests)-min(r['task_start_epoch'] for r in tests),
    sum_test_task_seconds=sum(r['task_end_epoch']-r['task_start_epoch'] for r in tests),
    median_test_wall_seconds=statistics.median(r['wall_seconds'] for r in tests),
    peak_test_memory_MB=max(r['memory_MB'] for r in tests),
    peak_test_disk_KB=max(r['disk_KB'] for r in tests),
    sum_analysis_wall_seconds=sum(r['wall_seconds'] for r in rows),
    execution_window_seconds=max(r['task_end_epoch'] for r in rows)-min(r['task_start_epoch'] for r in rows),
    note='Execution window includes scheduling gaps between stages. No matched serial benchmark or end-to-end speedup claim.')
with (base/'results/job_resources.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
(base/'results/parallel_execution.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
