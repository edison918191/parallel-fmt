#!/usr/bin/env python3
"""Batching/scheduling experiments: stats-off timing and separate JSON probes."""
import argparse
import csv
import datetime
import itertools
import json
import os
import pathlib
import random
import statistics
import subprocess
import tempfile
import time

from run_batching import generate
from run_thread_scaling import digest, positive

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = dict(os.environ, LC_ALL='C')


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def quartile(values, fraction):
    values = sorted(values)
    x = (len(values)-1)*fraction
    lo = int(x)
    return values[lo] + (values[min(lo+1, len(values)-1)]-values[lo])*(x-lo)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary', type=pathlib.Path, default=ROOT/'parallel_fmt')
    p.add_argument('--phase-start', type=pathlib.Path, required=True)
    p.add_argument('--output', type=pathlib.Path, required=True)
    p.add_argument('--workers', nargs='+', type=positive, default=[1,4,8])
    p.add_argument('--modes', nargs='+', choices=['single','fixed','size','queue','adaptive'], default=['single','fixed','adaptive'])
    p.add_argument('--schedulers', nargs='+', choices=['dynamic','static'], default=['dynamic'])
    p.add_argument('--sizes', nargs='+', type=positive, default=[32])
    p.add_argument('--budgets', nargs='+', type=positive, default=[16384])
    p.add_argument('--profiles',type=pathlib.Path,help='JSON profiles selected on a different seed; keys mode/batch_size/target_bytes')
    p.add_argument('--queue-size', type=positive, default=32)
    p.add_argument('--task-budget', type=positive, help='instead use ceil(task-budget / maximum batch cap) slots; approximate tasks only')
    p.add_argument('--size-mib', type=positive, default=8)
    p.add_argument('--repeats', type=positive, default=10)
    p.add_argument('--diagnostic-repeats', type=positive, default=1)
    p.add_argument('--seed', type=int, default=42, help='workload seed')
    p.add_argument('--overhead', action='store_true', help='also time --stats-detail runs; diagnostics remain separate')
    p.add_argument('--workloads', nargs='+', choices=['short','uniform','mixed','skewed'], default=['short','uniform','mixed','skewed'])
    a=p.parse_args()
    if a.repeats<2:
        p.error('at least two repeats required')
    out=a.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    binary=a.binary.resolve(); baseline=a.phase_start.resolve()
    configurations=[]
    choices=[]
    if a.profiles:
        profiles=json.loads(a.profiles.read_text())
        if isinstance(profiles,dict): profiles=profiles['profiles']
        choices=[(r['mode'],int(r['batch_size']),int(r['target_bytes'])) for r in profiles]
        if any(mode not in ('single','fixed','size','queue','adaptive') or k<1 or budget<1 for mode,k,budget in choices):
            p.error('invalid profiles')
    else:
        for mode in dict.fromkeys(a.modes):
            for k in ([1] if mode=='single' else sorted(set(a.sizes))):
                for budget in (sorted(set(a.budgets)) if mode in ('size','adaptive') else [a.budgets[0]]):
                    choices.append((mode,k,budget))
    for scheduler,j in itertools.product(dict.fromkeys(a.schedulers),sorted(set(a.workers))):
        for mode,k,budget in choices:
            cap=2*k if mode=='queue' else k
            queue=(a.task_budget+cap-1)//cap if a.task_budget else a.queue_size
            cmd=[str(binary),'-w','80','-j',str(j),'--batch',mode,'--batch-size',str(k),
                 '--target-bytes',str(budget),'--queue-size',str(queue)]
            if scheduler!='dynamic':
                cmd += ['--scheduler',scheduler]
            configurations.append((dict(scheduler=scheduler,mode=mode,workers=j,batch_size=k,target_bytes=budget,queue=queue),cmd))
    metadata=dict(started_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  args={k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},
                  binary_sha256=digest(binary),phase_start_sha256=digest(baseline),
                  logical_cpus=os.cpu_count(),inputs=[],configurations=[dict(**key,command=cmd) for key,cmd in configurations])
    raw=[]; runs=[]; workers=[]; checks=[]
    rng=random.Random(4242)
    def execute(cmd, output):
        result=subprocess.run(cmd,stdout=output,stderr=subprocess.PIPE,timeout=300,env=ENV)
        if result.returncode:
            raise RuntimeError('failed command %r: %r' % (cmd,result.stderr))
        return result
    with tempfile.TemporaryDirectory(prefix='fmt-diag-') as tmp, open(os.devnull,'wb') as devnull, \
            (out/'raw.csv').open('w',newline='') as rawfile, (out/'diagnostics.jsonl').open('w') as jsonfile:
        tmp=pathlib.Path(tmp); writer=None
        for workload in dict.fromkeys(a.workloads):
            path=tmp/'input'; size=generate(path,workload,a.size_mib*1024**2,seed=a.seed)
            metadata['inputs'].append(dict(workload=workload,bytes=size,sha256=digest(path),seed=a.seed))
            (out/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
            with (tmp/'reference').open('wb') as stream:
                execute([str(baseline),'-w','80',str(path)],stream)
            expected=digest(tmp/'reference')
            for key,cmd in configurations:
                with (tmp/'actual').open('wb') as stream:
                    execute([*cmd,str(path)],stream)
                actual=digest(tmp/'actual')
                same=subprocess.run(['cmp','-s',str(tmp/'reference'),str(tmp/'actual')]).returncode==0
                with (tmp/'actual').open('wb') as stream:
                    execute([*cmd,'--stats-detail',str(path)],stream)
                detail_hash=digest(tmp/'actual')
                checks.append(dict(workload=workload,**key,sha256=actual,detail_sha256=detail_hash,
                                   correct=actual==expected and detail_hash==expected and same))
                write_csv(out/'correctness.csv',checks)
                if actual!=expected or detail_hash!=expected or not same:
                    raise RuntimeError('output mismatch: %r' % key)
                execute([*cmd,str(path)],devnull)  # warm-up
            for repeat in range(a.repeats):
                order=[(key,cmd,on) for key,cmd in configurations for on in ((False,True) if a.overhead else (False,))]
                rng.shuffle(order)
                for key,cmd,on in order:
                    command=[*cmd,*(['--stats-detail'] if on else []),str(path)]
                    start=time.perf_counter()
                    execute(['/usr/bin/time','-f','%U,%S,%M','-o',str(tmp/'time'),*command],devnull)
                    elapsed=time.perf_counter()-start
                    user,system,rss=(tmp/'time').read_text().strip().split(',')
                    row=dict(workload=workload,**key,detail=int(on),repeat=repeat,bytes=size,elapsed_s=elapsed,
                             throughput_mib_s=size/1024**2/elapsed,user_s=float(user),sys_s=float(system),peak_rss_kib=int(rss))
                    if writer is None:
                        writer=csv.DictWriter(rawfile,fieldnames=list(row)); writer.writeheader()
                    writer.writerow(row); rawfile.flush(); raw.append(row)
                print('%s timed %d/%d' % (workload,repeat+1,a.repeats),flush=True)
            for repeat in range(a.diagnostic_repeats):
                order=list(configurations); rng.shuffle(order)
                for key,cmd in order:
                    result=execute([*cmd,'--stats-detail',str(path)],devnull)
                    detail=json.loads(result.stderr)
                    if detail['submitted']!=detail['claimed'] or detail['claimed']!=detail['written']:
                        raise RuntimeError('incomplete pipeline counters')
                    if sum(w['tasks'] for w in detail['workers'])!=detail['tasks']:
                        raise RuntimeError('incomplete worker task counters')
                    tags=dict(workload=workload,**key,repeat=repeat)
                    jsonfile.write(json.dumps(dict(**tags,metrics=detail))+'\n'); jsonfile.flush()
                    scalar={k:v for k,v in detail.items() if not isinstance(v,(list,dict)) and k!='scheduler'}
                    formats=[w['worker_format_ns'] for w in detail['workers']]
                    scalar['format_imbalance_max_over_mean']=max(formats)/statistics.mean(formats) if any(formats) else 0
                    runs.append(dict(**tags,**scalar))
                    for worker in detail['workers']:
                        workers.append(dict(**tags,**worker))
            write_csv(out/'diagnostic_runs.csv',runs); write_csv(out/'workers.csv',workers)
    groups={}
    for r in raw:
        key=tuple(r[k] for k in ('workload','scheduler','mode','workers','batch_size','target_bytes','queue','detail'))
        groups.setdefault(key,[]).append(r)
    summary=[]
    for key,values in groups.items():
        tags=dict(zip(('workload','scheduler','mode','workers','batch_size','target_bytes','queue','detail'),key))
        elapsed=[r['elapsed_s'] for r in values]
        summary.append(dict(**tags,samples=len(values),median_elapsed_s=statistics.median(elapsed),
                            q25_elapsed_s=quartile(elapsed,.25),q75_elapsed_s=quartile(elapsed,.75),
                            stdev_elapsed_s=statistics.stdev(elapsed),
                            median_throughput_mib_s=statistics.median(r['throughput_mib_s'] for r in values),
                            median_peak_rss_kib=statistics.median(r['peak_rss_kib'] for r in values)))
    write_csv(out/'summary.csv',summary)
    metadata['completed_at']=datetime.datetime.now(datetime.timezone.utc).isoformat()
    (out/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print('Results:',out,flush=True)


if __name__=='__main__':
    main()
