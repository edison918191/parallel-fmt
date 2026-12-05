#!/usr/bin/env python3
"""SMOKE only: deterministic real-contender byte checks and plot."""
import argparse
import datetime
import pathlib
import subprocess
import sys
from plot_external_eval import plot
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=pathlib.Path);p.add_argument('--fmt');p.add_argument('--parallel');a=p.parse_args()
out=(a.output or ROOT/'benchmarks/runs'/('smoke_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))).resolve()
cmd=[sys.executable,str(ROOT/'benchmarks/run_external_eval.py'),'--profile','smoke','--sections','overall','--workers','1,2','--repeats','1','--output',str(out)]
for name in ('fmt','parallel'):
    if getattr(a,name):cmd+=['--'+name,getattr(a,name)]
r=subprocess.run(cmd)
if (out/'summary.csv').exists():
    try:print('SMOKE plots:',plot(out))
    except ImportError:print('BLOCKED plotting: install requirements.txt; measurements retained');sys.exit(2)
print('SMOKE output:',out);sys.exit(r.returncode)
