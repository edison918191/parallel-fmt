#!/usr/bin/env python3
"""Force small real GP records to expose cross-process fmt state dependencies."""
import argparse
import csv
import json
import os
import pathlib
import shlex
import shutil
import subprocess
from run_final_eval import sha
from test_support_external import edge_fixtures

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=pathlib.Path);p.add_argument('--block',type=int,default=16);a=p.parse_args()
    if a.block<1:p.error('--block must be positive')
    out=a.output.resolve();out.mkdir(parents=True,exist_ok=False);gnu=shutil.which('fmt');parallel=shutil.which('parallel')
    if not gnu or not parallel:raise SystemExit('BLOCKED: GNU fmt and actual GNU Parallel required')
    version=subprocess.check_output([parallel,'--version'],text=True)
    if 'GNU parallel' not in version:raise SystemExit('BLOCKED: not GNU Parallel')
    rows=[];commands=[];env=dict(os.environ,LC_ALL='C',PARALLEL='')
    for name,data in edge_fixtures().items():
        src=out/(name+'.txt');src.write_bytes(data);reference=out/(name+'.gnu')
        reference.write_bytes(subprocess.check_output([gnu,'-w','80'],input=data,env=env))
        for mode in ('pipe','pipepart'):
            actual=out/(name+'.'+mode+'.out');job=out/(name+'.'+mode+'.tsv')
            cmd=[parallel,'--will-cite','--'+mode,'-k','-j','4','--recend','\n\n','--block',str(a.block),'--joblog',str(job)]
            if mode=='pipepart':cmd+=['-a',str(src)]
            cmd+=[shlex.quote(gnu)+' -w 80']
            with src.open('rb') as source,actual.open('wb') as dest:r=subprocess.run(cmd,stdin=source,stdout=dest,stderr=subprocess.PIPE,env=env,timeout=60)
            cmp=subprocess.run(['cmp',str(reference),str(actual)],capture_output=True)
            (out/(name+'.'+mode+'.stderr')).write_bytes(r.stderr)
            commands.append(dict(argv=cmd,exit=r.returncode,cmp_exit=cmp.returncode))
            with job.open(newline='') as f:jobs=list(csv.DictReader(f,delimiter='\t'))
            rows.append(dict(fixture=name,mode=mode,block=a.block,jobs=len(jobs),status='MATCH' if not r.returncode and not cmp.returncode else 'INVALID',exit=r.returncode,input_sha256=sha(src),actual_sha256=sha(actual),gnu_sha256=sha(reference),first_difference=(cmp.stdout+cmp.stderr).decode().strip()))
    with (out/'correctness.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    (out/'commands.json').write_text(json.dumps(commands,indent=2)+'\n')
    (out/'tools.json').write_text(json.dumps({'parallel_version':version,'parallel_sha256':sha(parallel),'fmt_sha256':sha(gnu)},indent=2)+'\n')
    for mode in ('pipe','pipepart'):print(mode,[(r['fixture'],r['status'],r['jobs']) for r in rows if r['mode']==mode])

if __name__=='__main__':main()
