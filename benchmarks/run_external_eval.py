#!/usr/bin/env python3
"""Portable frozen GNU/GNU Parallel/Pthreads comparison, schema external-v1."""
import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import pathlib
import random
import shlex
import shutil
import statistics
import subprocess
import sys

from environment import inventory, available_cpus
from run_batching import generate
from run_final_eval import Campaign, sha, identity, write_csv, append_csv, read_csv, quantile

ROOT=pathlib.Path(__file__).resolve().parents[1]
ENV=dict(os.environ,LC_ALL='C',PARALLEL='')
FLAGS=['-std=c11','-D_POSIX_C_SOURCE=200809L','-O2','-Wall','-Wextra','-Wpedantic','-pthread']
KINDS=('short','uniform','mixed','skewed')


def concurrency(rows):
    events=[]
    for row in rows:
        start=float(row['Starttime']);duration=float(row['JobRuntime'])
        if duration>0:events.extend([(start,1),(start+duration,-1)])
    live=maximum=0
    for _,delta in sorted(events,key=lambda x:(x[0],x[1])):
        live+=delta;maximum=max(maximum,live)
    return maximum


def tune_choice(rows, candidates):
    """Require the identical complete (workload,W) pilot matrix for each block."""
    cells={(r['workload'],int(r['workers'])) for r in rows}
    scores={};excluded={}
    for block in candidates:
        group={(r['workload'],int(r['workers'])):float(r['median_s']) for r in rows if r['block']==block and r['complete']}
        if set(group)!=cells or not cells:
            excluded[block]='incomplete common pilot matrix';continue
        # A common per-cell reference cancels in selection, but is explicit here.
        refs={cell:min(float(r['median_s']) for r in rows if (r['workload'],int(r['workers']))==cell and r['complete']) for cell in cells}
        scores[block]=math.exp(statistics.mean(math.log(group[c]/refs[c]) for c in cells))
    return {'selected':min(scores,key=scores.get) if scores else None,'scores':scores,'excluded':excluded,'cells':len(cells)}


class External:
    command=Campaign.command
    def __init__(self,a):
        self.a=a;self.out=a.output.resolve();self.out.mkdir(parents=True,exist_ok=False)
        for name in ('build','inputs','logs','gp_jobs','diagnostics','correctness_outputs'):(self.out/name).mkdir()
        self.configs=[];self.checked={};self.raw=[];self.inputs={};self.refs={};self.tuned={};self.blocked=0
        self.gnu=self.tool(a.fmt,'fmt','GNU coreutils');self.parallel=self.tool(a.parallel,'parallel','GNU parallel',optional=True)
        self.timer=self.tool(a.time,'/usr/bin/time','GNU time');self.compiler=shutil.which(a.cc)
        if not self.compiler:raise RuntimeError('BLOCKED: compiler not found: '+a.cc)
        self.tools={}
        for name,path in [('fmt',self.gnu),('parallel',self.parallel),('time',self.timer),('cc',self.compiler)]:
            self.tools[name]={'path':path,'sha256':sha(path) if path else None,'version':self.version(path) if path else 'BLOCKED'}
        (self.out/'environment.json').write_text(json.dumps(inventory(),indent=2)+'\n')
        self.freeze()
        harness=self.out/'build/harness';harness.mkdir()
        harness_sources=[p for p in (ROOT/'benchmarks').glob('*.py') if p.name!='write_final_reports.py']
        for p in harness_sources:shutil.copy2(p,harness/p.name)
        self.meta=dict(schema='external-v1',profile=a.profile,label='SMOKE' if a.profile=='smoke' else 'FORMAL' if a.profile=='full' else 'QUICK',
                       args={k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},tools=self.tools,
                       source_hashes=self.source_hashes,binary_hashes={k:sha(v) for k,v in self.binaries.items()},runner_sha256=sha(__file__),
                       baseline_commit=self.original_manifest['commit'],flags=FLAGS,locale='C',width=80,available_cpus=available_cpus(),
                       harness_hashes={p.name:sha(p) for p in harness_sources},
                       oversubscribed_workers=[w for w in a.workers if w+1>available_cpus()],
                       delivery='seekable stdin; GP pipepart reads same regular file directly; stdout=/dev/null',
                       cpu_scope='GNU time user+sys covers own processes/threads; GP descendant CPU scope unvalidated and omitted',
                       gp_memory='omitted: GNU time RSS is not aggregate process-tree peak',
                       prior_evidence='benchmarks/final_eval/20261205_01 (pre-fix historical; no row reuse)',
                       warm_cache='correctness and separate one warmup per configuration; seeded interleaving per repeat')
        (self.out/'metadata.json').write_text(json.dumps(self.meta,indent=2)+'\n')
    def version(self,path):
        r=subprocess.run([path,'--version'],capture_output=True,text=True,env=ENV,timeout=10)
        return (r.stdout+r.stderr).splitlines()[0] if r.stdout+r.stderr else ''
    def tool(self,explicit,name,signature,optional=False):
        path=shutil.which(explicit or name)
        if path:
            path=str(pathlib.Path(path).resolve())
            if signature.lower() not in self.version(path).lower():raise RuntimeError('BLOCKED: wrong tool identity: '+path)
        elif not optional:raise RuntimeError('BLOCKED: missing '+name)
        return path
    def must(self,cmd,cwd=None):
        r=subprocess.run(list(map(str,cmd)),cwd=cwd,env=ENV,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        with (self.out/'logs/build.log').open('ab') as f:f.write((shlex.join(list(map(str,cmd)))+'\n').encode()+r.stdout)
        if r.returncode:raise RuntimeError('Build failed: '+r.stdout.decode(errors='replace'))
    def freeze(self):
        latest=self.out/'build/latest';latest.mkdir()
        sources=list(ROOT.glob('*.c'))+list(ROOT.glob('*.h'))+[ROOT/'Makefile']
        self.source_hashes={p.name:sha(p) for p in sources}
        for p in sources:shutil.copy2(p,latest/p.name)
        names=['parallel_fmt.c','scheduler.c','writer.c','metrics.c','parser.c','formatter.c']
        self.must([self.compiler,*FLAGS,*names,'-o','parallel_fmt'],cwd=latest)
        self.must([self.compiler,*FLAGS,'-I',latest,ROOT/'benchmarks/parser_count.c','parser.c','-o','parser_count'],cwd=latest)
        original=self.out/'build/original';original.mkdir()
        base=ROOT/'benchmarks/baselines/original';self.original_manifest=json.loads((base/'manifest.json').read_text())
        for name,digest in self.original_manifest['files'].items():
            if sha(base/name)!=digest:raise RuntimeError('Pinned original source hash mismatch: '+name)
            shutil.copy2(base/name,original/name)
        self.must([self.compiler,*FLAGS,'parallel_fmt.c','parser.c','formatter.c','-o','parallel_fmt'],cwd=original)
        self.binaries={'latest':str(latest/'parallel_fmt'),'original':str(original/'parallel_fmt')};self.counter=str(latest/'parser_count')
    def add_input(self,key,path,seed,**extra):
        count=json.loads(subprocess.check_output([self.counter,str(path)],env=ENV))
        assert count['last_end']==path.stat().st_size
        self.inputs[key]=dict(path=str(path.relative_to(self.out)),bytes=path.stat().st_size,sha256=sha(path),seed=seed,parser_tasks=count['tasks'],**extra)
        (self.out/'input_manifest.json').write_text(json.dumps(self.inputs,indent=2)+'\n')
    def workloads(self,prefix,size,seed):
        for kind in KINDS:
            key=prefix+'_'+kind;path=self.out/'inputs'/(key+'.txt');generate(path,kind,int(size*1024**2),seed=seed)
            self.add_input(key,path,seed,target_mib=size)
        return [prefix+'_'+k for k in KINDS]
    def partition(self):
        paths={k:self.out/'inputs'/(k+'.txt') for k in ('indent','blank_control','continuous')}
        streams={k:p.open('wb') for k,p in paths.items()};rng=random.Random(43);size=count=0;h=hashlib.sha256()
        try:
            while size<self.a.aux_size_mib*1024**2:
                line=('record%07d '%count+' '.join(rng.choices('parallel parsing formatting workers preserve order'.split(),k=63))).encode()+b'\n'
                prefix=b'    ' if count%2 else b''
                streams['indent'].write(prefix+line);streams['blank_control'].write(prefix+line+b'\n');streams['continuous'].write(line)
                h.update(line);size+=len(line);count+=1
        finally:
            for stream in streams.values():stream.close()
        for key,path in paths.items():
            self.add_input(key,path,43,records=count,canonical_words_sha256=h.hexdigest())
            assert self.inputs[key]['parser_tasks']==(1 if key=='continuous' else count)
        return list(paths)
    def config(self,section,work,variant,w=1,block='1M'):
        d=dict(experiment=section,workload=work,variant=variant,workers=w,queue=2*w if variant in ('O','S','F','A') else 0,
               block=block if variant.startswith('GP') else '',input_sha256=self.inputs[work]['sha256'],bytes=self.inputs[work]['bytes'])
        d['config_hash']=identity(dict(**d,binaries=self.meta['binary_hashes'],tools=self.tools,flags=FLAGS,recend='\n\n'))
        self.configs.append(d);write_csv(self.out/'planned.csv',self.configs);return d
    def argv(self,c,joblog=None,detail=False):
        v=c['variant'];w=str(c['workers']);path=str(self.out/self.inputs[c['workload']]['path'])
        if v=='G':cmd=[self.gnu,'-w','80']
        elif v.startswith('GP'):
            if not self.parallel:return None
            mode='--pipepart' if 'pipepart' in v else '--pipe'
            cmd=[self.parallel,'--will-cite',mode,'-k','-j',w,'--recend','\n\n','--block',c['block']]
            if mode=='--pipepart':cmd+=['-a',path]
            if joblog:cmd+=['--joblog',str(joblog)]
            cmd+=[shlex.quote(self.gnu)+' -w 80']
        else:
            cmd=[self.binaries['original' if v=='O' else 'latest'],'-j',w,'-w','80']
            if v!='O':
                cmd+=['--batch',{'S':'single','F':'fixed','A':'adaptive'}[v],'--batch-size','32','--target-bytes','16384','--queue-size',str(c['queue'])]
                if detail:cmd+=['--stats-detail']
        return cmd
    def invoke(self,c,dest,timed=False,joblog=None,detail=False):
        cmd=self.argv(c,joblog,detail);path=self.out/self.inputs[c['workload']]['path']
        if cmd is None:return None
        timepath=self.out/'logs'/(c['config_hash']+'.time')
        if timed:cmd=[self.timer,'-f','%U,%S,%M','-o',str(timepath),*cmd]
        with path.open('rb') as src:
            r=self.command(cmd,stdin=src,stdout=dest,env=ENV,timeout=self.a.timeout)
        r.update(user_s='',sys_s='',peak_rss_kib='')
        if timed and not r['exit_code'] and not r['timeout']:
            user,system,rss=timepath.read_text().strip().split(',')
            if not c['variant'].startswith('GP'):r.update(user_s=user,sys_s=system,peak_rss_kib=rss)
        return r
    def check(self,c):
        key=c['config_hash']
        if key in self.checked:return self.checked[key]
        work=c['workload'];ref=self.out/'correctness_outputs'/(work+'.gnu')
        if work not in self.refs:
            with (self.out/self.inputs[work]['path']).open('rb') as src,ref.open('wb') as dest:
                r=self.command([self.gnu,'-w','80'],stdin=src,stdout=dest,env=ENV,timeout=self.a.timeout)
            if r['exit_code'] or r['timeout']:raise RuntimeError('GNU correctness reference failed')
            self.refs[work]=sha(ref)
        actual=self.out/'correctness_outputs'/(key+'.out')
        with actual.open('wb') as dest:r=self.invoke(c,dest)
        tags={k:c[k] for k in ('config_hash','experiment','workload','variant','workers','block')}
        if r is None:row=dict(**tags,status='BLOCKED',exit_code='',sha256='',gnu_sha256=self.refs[work],cmp_exit='',first_difference='missing GNU Parallel',stderr_log='');self.blocked+=1
        else:
            log='logs/'+key+'_correctness.log';(self.out/log).write_bytes(r['stderr'])
            cmp=self.command(['cmp',str(ref),str(actual)],env=ENV)
            first=(cmp['stdout']+cmp['stderr']).decode(errors='replace').strip()
            row=dict(**tags,status='MATCH' if not r['exit_code'] and not r['timeout'] and not cmp['exit_code'] and sha(actual)==self.refs[work] else 'INVALID',
                     exit_code=r['exit_code'],sha256=sha(actual),gnu_sha256=self.refs[work],cmp_exit=cmp['exit_code'],first_difference=first,stderr_log=log)
            if row['status']=='INVALID':
                (self.out/'logs'/(key+'_mismatch.json')).write_text(json.dumps({'input_prefix':repr((self.out/self.inputs[work]['path']).read_bytes()[:512]),'actual_prefix':repr(actual.read_bytes()[:512]),'gnu_prefix':repr(ref.read_bytes()[:512])},indent=2))
        self.checked[key]=row;append_csv(self.out/'correctness.csv',row)
        # Keep only GNU reference and invalid output; successful full output is regenerable.
        if row['status']!='INVALID':actual.unlink()
        return row
    def measure(self,configs,repeats):
        valid=[c for c in configs if self.check(c)['status']=='MATCH'];rng=random.Random(self.a.seed)
        with open(os.devnull,'wb') as sink:
            for c in valid:
                r=self.invoke(c,sink);(self.out/'logs'/(c['config_hash']+'_warmup.log')).write_bytes(r['stderr'])
                if r['exit_code'] or r['timeout']:raise RuntimeError('Warmup failed')
            for repeat in range(repeats):
                order=list(valid);rng.shuffle(order)
                for c in order:
                    r=self.invoke(c,sink,timed=True);log='logs/'+c['config_hash']+'_r%d.log'%repeat;(self.out/log).write_bytes(r['stderr'])
                    row=dict(**c,repeat=repeat,status='TIMEOUT' if r['timeout'] else 'ERROR' if r['exit_code'] else 'OK',exit_code=r['exit_code'],elapsed_s=r['elapsed_s'],user_s=r['user_s'],sys_s=r['sys_s'],peak_rss_kib=r['peak_rss_kib'],throughput_mib_s=c['bytes']/1024**2/r['elapsed_s'],stderr_log=log)
                    self.raw.append(row);append_csv(self.out/'raw.csv',row)
                print(configs[0]['experiment'],configs[0]['workload'],'repeat',repeat+1,'/',repeats,flush=True)
            for c in valid:
                if c['variant']=='G' or c['variant']=='O':continue
                log=self.out/'gp_jobs'/(c['config_hash']+'.tsv') if c['variant'].startswith('GP') else None
                r=self.invoke(c,sink,joblog=log,detail=True)
                (self.out/'diagnostics'/(c['config_hash']+'.stderr')).write_bytes(r['stderr'])
                tags={k:c[k] for k in ('config_hash','experiment','workload','variant','workers','block')}
                d=dict(**tags,status='OK' if not r['exit_code'] and not r['timeout'] else 'ERROR',parser_tasks=self.inputs[c['workload']]['parser_tasks'],batches='',workers_assigned='',executors_assigned='',worker_threads='',gp_jobs='',observed_max_concurrency='',cpu_cores_mean='',record_warnings=r['stderr'].decode(errors='replace') if log else '')
                if log and log.exists():
                    import csv
                    with log.open(newline='') as f:jobs=list(csv.DictReader(f,delimiter='\t'))
                    d.update(gp_jobs=len(jobs),observed_max_concurrency=concurrency(jobs))
                    if any(int(j['Exitval']) or int(j['Signal']) for j in jobs):d['status']='ERROR'
                elif not log and d['status']=='OK':
                    m=json.loads(r['stderr']);d.update(batches=m['submitted'],workers_assigned=0 if m.get('inline_execution') else sum(w['tasks']>0 for w in m['workers']),executors_assigned=sum(w['tasks']>0 for w in m['workers']),worker_threads=m.get('worker_threads',len(m['workers'])))
                    (self.out/'diagnostics'/(c['config_hash']+'.json')).write_text(json.dumps(m,indent=2)+'\n')
                append_csv(self.out/'diagnostics.csv',d)
        self.summary()
    def summary(self):
        groups=collections.defaultdict(list)
        for r in self.raw:
            if r['status']=='OK' and self.checked[r['config_hash']]['status']=='MATCH':groups[r['config_hash']].append(r)
        rows=[]
        med={key:statistics.median(r['elapsed_s'] for r in samples) for key,samples in groups.items()}
        for key,samples in groups.items():
            c=samples[0];times=[r['elapsed_s'] for r in samples];g=next((v for k,v in med.items() if groups[k][0]['experiment']==c['experiment'] and groups[k][0]['workload']==c['workload'] and groups[k][0]['variant']=='G'),None)
            one=next((v for k,v in med.items() if groups[k][0]['experiment']==c['experiment'] and groups[k][0]['workload']==c['workload'] and groups[k][0]['variant']==c['variant'] and groups[k][0]['workers']==1 and groups[k][0]['block']==c['block']),None)
            row={k:c[k] for k in ('config_hash','experiment','workload','variant','workers','queue','block','bytes')}
            row.update(samples=len(samples),median_s=med[key],q25_s=quantile(times,.25),q75_s=quantile(times,.75),throughput_mib_s=c['bytes']/1024**2/med[key],speedup_vs_gnu=g/med[key] if g else '',relative_speedup=one/med[key] if one else '',efficiency=one/med[key]/c['workers'] if one else '',cpu_cores_mean=statistics.median((float(r['user_s'])+float(r['sys_s']))/r['elapsed_s'] for r in samples) if c['user_s']!='' else '',complete=len(samples)==self.a.repeats)
            rows.append(row)
        write_csv(self.out/'summary.csv',rows);return rows
    def run(self):
        from test_support_external import edge_fixtures
        for name,data in edge_fixtures().items():
            path=self.out/'inputs'/('fixture_'+name+'.txt');path.write_bytes(data);key='fixture_'+name;self.add_input(key,path,None)
            variants=('G','GP-pipe-default','GP-pipepart-default') if self.a.external_only else ('G','GP-pipe-default','GP-pipepart-default','O','F','A')
            for v in variants:self.check(self.config('fixtures',key,v,4 if v!='G' else 1,block='64K'))
        if 'partition' in self.a.sections:
            for work in self.partition():
                cs=[self.config('partition',work,'G')]
                for w in (4,8):
                    variants=('GP-pipe-default','GP-pipepart-default') if self.a.external_only else ('GP-pipe-default','GP-pipepart-default','O','F','A')
                    for v in variants:cs.append(self.config('partition',work,v,w))
                self.measure(cs,self.a.repeats)
        if 'overall' in self.a.sections:
            for work in self.workloads('main',self.a.size_mib,42):
                cs=[self.config('overall',work,'G')]
                for w in self.a.workers:
                    variants=('GP-pipe-default','GP-pipepart-default') if self.a.external_only else ('GP-pipe-default','GP-pipepart-default','O','S','F','A')
                    cs.extend(self.config('overall',work,v,w) for v in variants)
                self.measure(cs,self.a.repeats)
        tuning={}
        if 'tuning' in self.a.sections:
            pilot=self.workloads('pilot',min(16,self.a.size_mib),42)
            for work in pilot:
                cs=[self.config('pilot',work,'G')]
                for w in (4,8):
                    for mode in ('pipe','pipepart'):
                        cs.extend(self.config('pilot',work,'GP-'+mode+'-pilot',w,b) for b in ('64K','256K','1M','4M'))
                self.measure(cs,self.a.pilot_repeats)
            summary=self.summary()
            for mode in ('pipe','pipepart'):
                rows=[dict(r,complete=int(r['samples'])==self.a.pilot_repeats) for r in summary if r['experiment']=='pilot' and r['variant']=='GP-'+mode+'-pilot']
                # Include missing cells explicitly so failed candidates cannot win by omission.
                existing={(r['workload'],int(r['workers']),r['block']) for r in rows}
                for work in pilot:
                    for w in (4,8):
                        for b in ('64K','256K','1M','4M'):
                            if (work,w,b) not in existing:rows.append(dict(workload=work,workers=w,block=b,complete=False,median_s=0))
                tuning[mode]=tune_choice(rows,('64K','256K','1M','4M'))
            (self.out/'gp_tuning.json').write_text(json.dumps(tuning,indent=2)+'\n')
            with (self.out/'commands.log').open('a') as log:
                log.write(json.dumps(dict(event='tuning_frozen',sha256=sha(self.out/'gp_tuning.json'),choices=tuning))+'\n')
            # Tuning choices frozen on disk before creating seed43 held-out inputs.
            for work in self.workloads('heldout',self.a.size_mib,43):
                cs=[self.config('heldout',work,'G')]
                for w in (4,8):
                    for mode in ('pipe','pipepart'):
                        cs.append(self.config('heldout',work,'GP-'+mode+'-default',w))
                        if tuning[mode]['selected']:cs.append(self.config('heldout',work,'GP-'+mode+'-tuned',w,tuning[mode]['selected']))
                    if not self.a.external_only:cs.extend(self.config('heldout',work,v,w) for v in ('F','A'))
                self.measure(cs,self.a.repeats)
            if 'partition' in self.a.sections:
                for work in ('indent','blank_control','continuous'):
                    cs=[]
                    for mode in ('pipe','pipepart'):
                        if tuning[mode]['selected']:
                            cs.extend(self.config('partition',work,'GP-'+mode+'-tuned',w,tuning[mode]['selected']) for w in (4,8))
                    if cs:self.measure(cs,self.a.repeats)
        if 'partition-matched' in self.a.sections or ('tuning' in self.a.sections and 'partition' in self.a.sections):
            if not tuning:
                if not self.a.tuning_from:raise RuntimeError('BLOCKED: partition-matched requires --tuning-from a frozen pilot JSON')
                source=self.a.tuning_from.resolve();tuning=json.loads(source.read_text())
                for mode in ('pipe','pipepart'):
                    if tuning.get(mode,{}).get('selected') not in ('64K','256K','1M','4M'):
                        raise RuntimeError('BLOCKED: no valid frozen global block for '+mode)
                (self.out/'gp_tuning.json').write_text(json.dumps(tuning,indent=2)+'\n')
                (self.out/'tuning_source.json').write_text(json.dumps(dict(path=str(source),sha256=sha(source)),indent=2)+'\n')
                with (self.out/'commands.log').open('a') as log:
                    log.write(json.dumps(dict(event='tuning_imported_before_partition',source=str(source),sha256=sha(source),choices=tuning))+'\n')
            works=['indent','blank_control','continuous']
            if not all(work in self.inputs for work in works):self.partition()
            for work in works:
                cs=[self.config('partition_matched',work,'G')]
                for w in (4,8):
                    for mode in ('pipe','pipepart'):
                        cs.append(self.config('partition_matched',work,'GP-'+mode+'-default',w))
                        if tuning[mode]['selected']:cs.append(self.config('partition_matched',work,'GP-'+mode+'-tuned',w,tuning[mode]['selected']))
                    if not self.a.external_only:cs.extend(self.config('partition_matched',work,v,w) for v in ('F','A'))
                self.measure(cs,self.a.repeats)
        if not tuning:(self.out/'gp_tuning.json').write_text(json.dumps({'status':'NOT_REQUESTED','reason':'tuning section excluded'},indent=2)+'\n')
        self.summary()
        # Fail if any frozen runtime source/tool/binary/input changed during measurements.
        for name,digest in self.source_hashes.items():assert sha(self.out/'build/latest'/name)==digest
        for name,p in self.binaries.items():assert sha(p)==self.meta['binary_hashes'][name]
        for v in self.tools.values():
            if v['path']:assert sha(v['path'])==v['sha256']
        for v in self.inputs.values():assert sha(self.out/v['path'])==v['sha256']
        (self.out/'acceptance.json').write_text(json.dumps(dict(planned=len(self.configs),timed=len(self.raw),correctness=dict(collections.Counter(r['status'] for r in self.checked.values())),provenance='PASS'),indent=2)+'\n')
        print('OUTPUT',self.out,flush=True)
        required_failure=any(r['status']!='MATCH' for r in self.checked.values() if r['variant'] in ('G','S','F','A'))
        return 2 if self.blocked else 1 if required_failure or any(r['status']!='OK' for r in self.raw) else 0


def positive(x):
    value=int(x)
    if value<1:raise argparse.ArgumentTypeError('must be positive')
    return value

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['smoke','quick','full'],default='quick')
    p.add_argument('--workers',help='comma-separated positive worker/job counts; explicit oversubscription allowed')
    p.add_argument('--repeats',type=positive);p.add_argument('--size-mib',type=positive);p.add_argument('--aux-size-mib',type=positive)
    p.add_argument('--pilot-repeats',type=positive,default=3);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--output',type=pathlib.Path);p.add_argument('--fmt');p.add_argument('--parallel');p.add_argument('--time');p.add_argument('--cc',default=os.environ.get('CC','cc'))
    p.add_argument('--sections',nargs='+',choices=['overall','partition','tuning','partition-matched'],default=['partition','overall','tuning'])
    p.add_argument('--tuning-from',type=pathlib.Path,help='frozen pilot JSON for a standalone partition-matched campaign')
    p.add_argument('--external-only',action='store_true');p.add_argument('--timeout',type=positive,default=300)
    p.add_argument('--plan-only',action='store_true')
    a=p.parse_args();a.repeats=a.repeats or {'smoke':2,'quick':3,'full':10}[a.profile];a.size_mib=a.size_mib or {'smoke':1,'quick':16,'full':100}[a.profile];a.aux_size_mib=a.aux_size_mib or (1 if a.profile=='smoke' else 16)
    try:a.workers=[positive(v) for v in a.workers.split(',')] if a.workers else [w for w in (1,2,4,8,16) if w<=available_cpus()]
    except (ValueError,argparse.ArgumentTypeError):p.error('--workers requires comma-separated positive integers')
    if len(set(a.workers))!=len(a.workers):p.error('duplicate worker counts')
    a.output=a.output or ROOT/'benchmarks/runs'/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'_gp')
    print('PLAN',json.dumps({k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},sort_keys=True),flush=True)
    print('MATRIX: 4 workload families; overall W='+','.join(map(str,a.workers))+
          '; partition/tuning/heldout W=4,8; G once per workload/repeat; pilot blocks=64K,256K,1M,4M; sections='+','.join(a.sections),flush=True)
    if a.plan_only:return 0
    return External(a).run()

if __name__=='__main__':sys.exit(main())
