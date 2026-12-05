#!/usr/bin/env python3
"""Frozen, resumable final evaluation; no application source modifications."""
import argparse
import collections
import csv
import datetime
import hashlib
import json
import math
import os
import pathlib
import random
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import time

from run_batching import generate

ROOT = pathlib.Path(__file__).resolve().parents[1]
FLAGS = '-std=c11 -D_POSIX_C_SOURCE=200809L -O2 -Wall -Wextra -Wpedantic'
ENV = dict(os.environ, LC_ALL='C')
BASE = ROOT/'benchmarks/phase2/20261204_01'
VERSION = 1


def sha(path):
    h = hashlib.sha256()
    with pathlib.Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read_csv(path):
    if not path.exists(): return []
    with path.open(newline='') as f: return list(csv.DictReader(f))


def write_csv(path, rows, fields=None):
    if not rows and not fields: return
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields or list(rows[0]))
        writer.writeheader(); writer.writerows(rows)


def append_csv(path, row):
    exists = path.exists() and path.stat().st_size > 0
    with path.open('a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        if not exists: writer.writeheader()
        writer.writerow(row); f.flush(); os.fsync(f.fileno())


def quantile(values, fraction):
    values = sorted(values); pos = (len(values)-1)*fraction; lo = int(pos)
    return values[lo]+(values[min(lo+1,len(values)-1)]-values[lo])*(pos-lo)


class Campaign:
    def __init__(self, args):
        self.a = args; self.out = args.output.resolve()
        if args.resume:
            if not (self.out/'metadata.json').exists(): raise RuntimeError('No prepared campaign to resume')
        else:
            self.out.mkdir(parents=True, exist_ok=False)
        for folder in ('logs','build','inputs','correctness_outputs','joblogs','boundary_logs'):
            (self.out/folder).mkdir(exist_ok=True)
        self.meta = json.loads((self.out/'metadata.json').read_text()) if args.resume else {}
        self.settings = dict(version=VERSION,mode=args.mode,size_mib=args.size_mib,repeats=args.repeats,
                             aux_size_mib=args.aux_size_mib,workers=args.workers,seed=42,width=80,
                             sections=args.sections,diagnostic_repeats=args.diagnostic_repeats)
        if self.meta and self.meta['settings'] != self.settings:
            raise RuntimeError('Resume settings differ: choose identical options or a new output directory')
        self.latest = self.out/'build/latest/parallel_fmt'
        self.original = self.out/'build/original/parallel_fmt'
        self.inspect = self.out/'build/task_count'
        self.correct = {r['config_hash']:r for r in read_csv(self.out/'correctness.csv')}
        self.raw = read_csv(self.out/'raw.csv')
        self.diags = read_csv(self.out/'diagnostics.csv')
        self.workers = read_csv(self.out/'workers.csv')
        self.diag_done = {(r['config_hash'],int(r['repeat'])) for r in self.diags}
        self.planned = []
        self.parallel = self.meta.get('tools',{}).get('parallel',{}).get('path') if self.meta else shutil.which('parallel')
        self.gp_block = '1M'

    def command(self, cmd, stdout=None, stdin=None, timeout=300, env=None, log=None):
        entry = dict(event='start',command_id=str(time.time_ns()),at=datetime.datetime.now(datetime.timezone.utc).isoformat(),argv=list(map(str,cmd)))
        with (self.out/'commands.log').open('a') as f: f.write(json.dumps(entry)+'\n')
        start = time.perf_counter()
        proc = subprocess.Popen(list(map(str,cmd)),stdin=stdin,stdout=stdout if stdout is not None else subprocess.PIPE,
                                stderr=subprocess.PIPE,env=env or ENV,start_new_session=True)
        timed_out = False
        try: output,error = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try: os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            output,error = proc.communicate()
        result = dict(exit_code=proc.returncode,timeout=timed_out,elapsed_s=time.perf_counter()-start,
                      stdout=output or b'',stderr=error or b'')
        with (self.out/'commands.log').open('a') as f:
            f.write(json.dumps(dict(event='result',command_id=entry['command_id'],exit_code=proc.returncode,timeout=timed_out,elapsed_s=result['elapsed_s']))+'\n')
        if log: (self.out/'logs'/log).write_bytes(result['stdout']+result['stderr'])
        return result

    def must(self, cmd, **kwargs):
        result = self.command(cmd,**kwargs)
        if result['exit_code'] or result['timeout']:
            raise RuntimeError('Command failed: %s\n%s' % (shlex.join(list(map(str,cmd))),result['stderr'].decode(errors='replace')))
        return result

    def prepare(self):
        if self.meta:
            if self.meta.get('runner_sha256') != sha(pathlib.Path(__file__)): raise RuntimeError('Evaluation runner changed; use a new output directory')
            for path,value in self.meta['binary_hashes'].items():
                if sha(self.out/path)!=value: raise RuntimeError('Frozen executable changed: '+path)
            return
        src = self.out/'build/latest'; src.mkdir(exist_ok=True)
        source_hashes = {}
        for path in ROOT.iterdir():
            if path.suffix in ('.c','.h') or path.name=='Makefile':
                shutil.copy2(path,src/path.name);source_hashes[path.name]=sha(path)
        shutil.copytree(ROOT/'tests',src/'tests',ignore=shutil.ignore_patterns('__pycache__','test_pipeline','test_batch_selector'))
        original = self.out/'build/original'; original.mkdir(exist_ok=True)
        for name in ('parallel_fmt.c','parser.c','parser.h','formatter.c','formatter.h'):
            source = BASE/'freeze/original_source'/name
            historic = self.must(['git','-C',ROOT,'show','8a63ea591ac83d8a110c6e19f36e661370fd2ae5:'+name])['stdout']
            if source.read_bytes()!=historic: raise RuntimeError('Original snapshot differs from git: '+name)
            shutil.copy2(source,original/name)
        compiler = shutil.which('gcc')
        self.must([compiler,*FLAGS.split(),'-pthread',original/'parallel_fmt.c',original/'parser.c',
                   original/'formatter.c','-o',self.original],log='build_original.log')
        self.must(['make','-C',src,'clean'],log='clean_latest.log')
        self.must(['make','-C',src,'CC='+compiler,'CFLAGS='+FLAGS],log='build_latest.log')
        self.must(['make','-C',src,'test'],timeout=360,log='release_tests.log')
        tools = {}
        for name,command in [('gcc',['gcc','--version']),('fmt',['fmt','--version']),('parallel',['parallel','--version']),('time',['/usr/bin/time','--version'])]:
            path = shutil.which(command[0]); text = self.command(command)['stdout'].decode(errors='replace') if path else 'NOT INSTALLED'
            tools[name]=dict(path=path,version=text)
        environment = {}
        for key,command in [('os',['uname','-a']),('cpu',['lscpu']),('affinity',['taskset','-pc',str(os.getpid())]),('ram',['free','-h'])]:
            r=self.command(command);environment[key]=(r['stdout']+r['stderr']).decode(errors='replace')
        for path in ('/proc/loadavg','/proc/pressure/memory','/proc/meminfo','/proc/self/cgroup',
                     '/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor',
                     '/sys/fs/cgroup/cpu/cpu.cfs_quota_us','/sys/fs/cgroup/cpu/cpu.cfs_period_us',
                     '/sys/fs/cgroup/cpu/user.slice/cpu.cfs_quota_us',
                     '/sys/fs/cgroup/memory/user.slice/user-1002.slice/user@1002.service/memory.limit_in_bytes'):
            try:environment[path]=pathlib.Path(path).read_text()
            except OSError as e:environment[path]=str(e)
        (self.out/'environment.json').write_text(json.dumps(environment,indent=2)+'\n')
        (self.out/'git_status.txt').write_bytes(self.must(['git','-C',ROOT,'status','--short'])['stdout'])
        (self.out/'working_tree.diff').write_bytes(self.must(['git','-C',ROOT,'diff','--binary'])['stdout'])
        help_text=self.must([self.latest,'--help'])['stdout'].decode()
        if '--scheduler' not in help_text or '|size|' not in help_text:raise RuntimeError('Missing latest features')
        (self.out/'latest_help.txt').write_text(help_text)
        probe = self.out/'build/boundary_probe.c'
        shutil.copy2(ROOT/'benchmarks/boundary_probe.c',probe)
        self.probe = self.out/'build/boundary_fmt'
        self.must([compiler,*FLAGS.split(),'-pthread','-I'+str(src),
                   *[src/n for n in ('parallel_fmt.c','scheduler.c','writer.c','metrics.c','parser.c','formatter.c')],
                   probe,'-Wl,--wrap=scheduler_submit','-o',self.probe],log='build_boundary_probe.log')
        counter = self.out/'build/parser_count.c'
        shutil.copy2(ROOT/'benchmarks/parser_count.c',counter)
        self.must([compiler,*FLAGS.split(),'-I'+str(src),counter,src/'parser.c','-o',self.inspect],log='build_parser_count.log')
        self.meta=dict(settings=self.settings,runner_sha256=sha(pathlib.Path(__file__)),started_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       source_hashes=source_hashes,tools=tools,compiler_flags=FLAGS+' -pthread',locale='C',
                       baseline_commit='8a63ea591ac83d8a110c6e19f36e661370fd2ae5',
                       binary_hashes={str(p.relative_to(self.out)):sha(p) for p in (self.latest,self.original,self.probe,self.inspect)},
                       original_parser_formatter_identical={n:sha(src/n)==sha(original/n) for n in ('parser.c','parser.h','formatter.c','formatter.h')},
                       memory_scope='GNU time peak RSS: single process including Pthreads; not aggregate GP tree; GP RSS excluded',
                       delivery='same stdin file redirection for ALL variants; Pthreads may spool; stats off for timed runs',
                       omissions=['GNU Parallel unavailable; no substitute' ] if not tools['parallel']['path'] else [])
        self.parallel=tools['parallel']['path']; self.save_meta()
        if not self.parallel:
            (self.out/'gp_tuning.json').write_text(json.dumps(dict(status='BLOCKED',reason='GNU Parallel not installed',
                install_command='sudo apt install parallel',pilot_blocks=['64K','256K','1M','4M'],
                criterion='minimum geometric mean normalized median over all pilot workloads at W4/8; freeze before seed43 validation'),indent=2)+'\n')
        self.inventory()

    def save_meta(self): (self.out/'metadata.json').write_text(json.dumps(self.meta,indent=2)+'\n')

    def inventory(self):
        entries=[
          ('G','GNU sequential','external','system fmt','system','baseline','none','external whole-system comparator','elapsed/throughput','not same implementation'),
          ('GP','GNU Parallel + GNU fmt','external','parallel --pipe -k --recend','system','available' if self.parallel else 'BLOCKED','--block','G / O / S','jobs/CPU/elapsed','process-tree RSS not measured'),
          ('O','Original Pthreads','B (scope supplied; name pending)','parallel_fmt.c: worker/dispatch/write_next','8a63ea5','baseline','historical clean build','G and S','wall time','already contains pool, TLS formatter and ordered writer'),
          ('P','Paragraph/indent parser','A (scope supplied; name pending)','parser.c: parse_file','same bytes as original','correctness/decomposition mechanism','not independently disabled','GP partitioning only if installed','tasks/correctness','causal speed contribution not isolated'),
          ('TLS','Worker-local formatter state','B (scope supplied; name pending)','formatter.c: _Thread_local / format_task','same bytes as original','correctness/parallelization mechanism','not independently disabled','none','correctness/scalability','no separately measured formatter optimization'),
          ('S','Scheduler/writer modularization','C (user-confirmed scope)','scheduler.c / writer.c / parallel_fmt.c','working-tree source hashes','measured refactor contrast','--batch single --scheduler dynamic','O same W and Q','elapsed','O/S compare refactor+associated lifecycle differences, not writer alone'),
          ('F','Fixed batching','C (user-confirmed scope)','scheduler.c: batch_select','working-tree source hashes','measured optimization','--batch fixed --batch-size 32','S same W/Q','elapsed/batches/RSS','Q measured in batches'),
          ('Z','Size-aware batching','C (user-confirmed scope)','scheduler.c: batch_select','working-tree source hashes','policy alternative','--batch size --batch-size 32 --target-bytes 16384','F / A','elapsed/RSS/HOL','oversized singleton; no byte memory bound'),
          ('Q','Queue-aware task cap','C (user-confirmed scope)','scheduler.c: batch_select','working-tree source hashes','policy alternative','--batch queue --batch-size 16','F/Z/A cap32','elapsed/boundaries','hard max 2K; not orthogonal factorial'),
          ('A','Queue-adjusted byte budget','C (user-confirmed scope)','scheduler.c: batch_select/scheduler_select','working-tree source hashes','policy alternative','--batch adaptive --batch-size 32 --target-bytes 16384','F/Z/Q cap32','elapsed/RSS/tier/boundaries','queue occupancy is not utilization'),
          ('ST','Static cyclic ownership','C (user-confirmed scope)','scheduler.c: scheduler_claim_for/available','working-tree source hashes','scheduling alternative','--scheduler static','dynamic same binary and policy','elapsed/worker imbalance','same shared mutex/ring, broadcast; not generic static scheduling'),
          ('ORDER','Ordered bounded ring/writer','C modularization; original writer authorship unconfirmed','writer.c / scheduler.c','working-tree source hashes','correctness/backpressure mechanism','Q only; ordering never disabled','capacity sweep','HOL/window/RSS','no valid isolated writer speedup claim'),
          ('METRICS','Opt-in runtime statistics','C (user-confirmed scope)','metrics.c / scheduler.c / writer.c','working-tree source hashes','measurement mechanism','--stats-detail','stats off','overhead/phase wall','diagnostic perturbation; threads overlap')]
        keys=['id','feature','owner','source','version','status','toggle','comparator','metric','limitation']
        write_csv(self.out/'variants.csv',[dict(zip(keys,row)) for row in entries])
        text='# Optimization inventory\n\nNames and exact individual authorship remain pending. A/B/C scopes supplied by the project owner; Git authors are provenance, not inferred ownership. No post-snapshot integrated commits were found.\n\n'
        text+='Parser and Formatter are byte-identical to original_source. No measured mmap, SIMD, memory-pool, streaming, lock-free or buffer-reuse optimization exists between these snapshots.\n\n'
        for row in entries:
            text+='- **%s — %s**: %s. Source `%s`; contrast: %s. Limitation: %s.\n' % (row[0],row[1],row[5],row[3],row[7],row[9])
        (self.out/'optimization_inventory.md').write_text(text)

    def inputs(self):
        manifest_path=self.out/'input_manifest.json'
        if manifest_path.exists():
            self.inputs_meta=json.loads(manifest_path.read_text())
            for r in self.inputs_meta.values():
                if sha(self.out/r['path'])!=r['sha256']:raise RuntimeError('Input changed: '+r['path'])
            return
        self.inputs_meta={}
        def add(key,path,kind,seed,size_label,**extra):
            r=dict(path=str(path.relative_to(self.out)),kind=kind,seed=seed,bytes=path.stat().st_size,sha256=sha(path),size_label=size_label,**extra)
            # Parser tasks are granularity, not utilization. Inspector output is retained.
            result=self.must([self.inspect,path],log='inspect_'+key+'.log')
            parsed=json.loads(result['stdout']);r['parser_tasks']=parsed['tasks']
            if parsed['last_end']!=r['bytes']: raise RuntimeError('Parser ranges do not cover input')
            self.inputs_meta[key]=r
        for group,size,seed in [('main',self.a.size_mib,42),('aux',self.a.aux_size_mib,43)]:
            for kind in ('short','uniform','mixed','skewed'):
                path=self.out/'inputs'/('%s_%s.txt'%(group,kind));generate(path,kind,size*1024**2,seed=seed)
                add(group+'_'+kind,path,kind,seed,size)
        rng=random.Random(43); paths={k:self.out/'inputs'/(k+'.txt') for k in ('indent','blank_control','continuous')}
        streams={k:p.open('wb') for k,p in paths.items()}; canonical=hashlib.sha256(); size=0;count=0
        while size<self.a.aux_size_mib*1024**2:
            line=('record%07d '%count+' '.join(rng.choices('parallel parsing formatting workers preserve order'.split(),k=63))).encode()+b'\n'
            prefix=b'    ' if count%2 else b''
            streams['indent'].write(prefix+line);streams['blank_control'].write(prefix+line+b'\n');streams['continuous'].write(line)
            canonical.update(line);size+=len(line);count+=1
        for stream in streams.values():stream.close()
        for kind,path in paths.items():
            add(kind,path,kind,43,self.a.aux_size_mib,records=count,canonical_words_sha256=canonical.hexdigest())
            expected=1 if kind=='continuous' else count
            if self.inputs_meta[kind]['parser_tasks']!=expected: raise RuntimeError('Partition structure mismatch: '+kind)
        fixtures={
          'empty':b'', 'eof':b'one paragraph without final newline',
          'ascii':b'alpha beta gamma\n\nsecond paragraph words\n',
          'indent_fixture':b'Normal words repeated here.\n    Indented words repeated here.\nNormal words return here.\n',
          'tab_fixture':b'word\tone two three four five six seven eight nine ten\n\n        First second third fourth fifth sixth seventh eighth ninth\n',
          'mixed_tabs':b'\tTabbed words here\n    spaces here\n\tTabs again here\n\n        Following text\n',
          'long_fixture':b'word '*20000+b'word\n'}
        for kind,data in fixtures.items():
            path=self.out/'inputs'/(kind+'.txt');path.write_bytes(data);add(kind,path,kind,None,'fixture')
        if self.a.size_mib==100:
            expected=json.loads((BASE/'scaling_A/metadata.json').read_text())['inputs']
            for r in expected:
                if self.inputs_meta['main_'+r['name']]['sha256']!=r['sha256']:raise RuntimeError('Phase 2 seed42 input differs')
        manifest_path.write_text(json.dumps(self.inputs_meta,indent=2)+'\n')

    def config(self,experiment,workload,variant,workers=1,queue=None,block=None):
        mode={'S':'single','F':'fixed','Z':'size','Q':'queue','A':'adaptive'}.get(variant)
        k=16 if variant=='Q' else 1 if variant=='S' else 32
        q=(2*workers if queue is None else queue) if mode else 2*workers if variant=='O' else 0
        if variant=='G':cmd=[self.meta['tools']['fmt']['path'],'-w','80']
        elif variant.startswith('GP'):
            cmd=([self.parallel,'--pipe','-k','-j',str(workers),'--recend','\n\n','--block',block or '1M',
                  shlex.join([self.meta['tools']['fmt']['path'],'-w','80'])] if self.parallel else [])
        elif variant=='O':cmd=[str(self.original),'-j',str(workers),'-w','80']
        else:cmd=[str(self.latest),'-j',str(workers),'-w','80','--scheduler','dynamic','--batch',mode,'--batch-size',str(k),'--target-bytes','16384','--queue-size',str(q)]
        cfg=dict(experiment=experiment,workload=workload,variant=variant,workers=workers,queue=q,
                 batch_size=k if mode else 0,target_bytes=16384 if variant in ('Z','A') else 0,
                 block=block or '1M' if variant.startswith('GP') else '',input_sha256=self.inputs_meta[workload]['sha256'],
                 bytes=self.inputs_meta[workload]['bytes'],command=cmd)
        cfg['config_hash']=identity(dict(config=cfg,binaries=self.meta['binary_hashes'],tools=self.meta['tools'],flags=FLAGS,locale='C'))
        self.planned.append({**{k:v for k,v in cfg.items() if k!='command'},'command':shlex.join(cmd)})
        return cfg

    def reference(self,workload):
        path=self.out/'correctness_outputs'/(workload+'_GNU.out')
        marker=path.with_suffix('.json')
        if not marker.exists():
            with (self.out/self.inputs_meta[workload]['path']).open('rb') as inp,path.open('wb') as output:
                r=self.command([self.meta['tools']['fmt']['path'],'-w','80'],stdin=inp,stdout=output)
            if r['exit_code'] or r['timeout']:raise RuntimeError('GNU reference failed')
            marker.write_text(json.dumps(dict(sha256=sha(path),exit_code=r['exit_code'])))
        return path,json.loads(marker.read_text())['sha256']

    def invoke(self,cfg,output,extra=(),timed=False,joblog=None,boundary=None):
        cmd=list(cfg['command'])
        if joblog and cfg['variant'].startswith('GP'):cmd[1:1]=['--joblog',str(joblog)]
        if boundary:cmd[0]=str(self.out/'build/boundary_fmt')
        cmd+=list(extra)
        timefile=self.out/'logs'/'current_time.txt'
        if timed and timefile.exists(): timefile.unlink()
        if timed:cmd=['/usr/bin/time','-f','%U,%S,%M','-o',str(timefile),*cmd]
        env=dict(ENV,BOUNDARY_LOG=str(boundary)) if boundary else ENV
        with (self.out/self.inputs_meta[cfg['workload']]['path']).open('rb') as inp:
            r=self.command(cmd,stdin=inp,stdout=output,env=env)
        r.update(user_s='',sys_s='',peak_rss_kib='')
        if timed and timefile.exists():
            text=timefile.read_text().strip().splitlines()
            try:
                user,system,rss=text[-1].split(',');r.update(user_s=float(user),sys_s=float(system),peak_rss_kib='' if cfg['variant'].startswith('GP') else int(rss))
            except (ValueError,IndexError):pass
        return r

    def check(self,cfg):
        h=cfg['config_hash']
        if h in self.correct:return self.correct[h]
        reference,expected=self.reference(cfg['workload'])
        actual=self.out/'correctness_outputs'/(h+'.out')
        if not cfg['command']:
            row=dict(config_hash=h,experiment=cfg['experiment'],workload=cfg['workload'],variant=cfg['variant'],workers=cfg['workers'],queue=cfg['queue'],status='BLOCKED',valid=False,exit_code='',gnu_exit_code=0,sha256='',gnu_sha256=expected,cmp_exit='',original_match='',stderr_log='',reason='GNU Parallel not installed')
        else:
            with actual.open('wb') as output:r=self.invoke(cfg,output)
            actual_hash=sha(actual)
            cmp=self.command(['cmp',reference,actual]); log=h+'_correctness.log'
            (self.out/'logs'/log).write_bytes(r['stderr']+cmp['stdout']+cmp['stderr'])
            valid=not r['exit_code'] and not r['timeout'] and not cmp['exit_code'] and actual_hash==expected
            oldfile=self.out/'correctness_outputs'/(cfg['workload']+'_original.out')
            if not oldfile.exists():
                with (self.out/self.inputs_meta[cfg['workload']]['path']).open('rb') as inp,oldfile.open('wb') as output:
                    old=self.command([self.original,'-j','4','-w','80'],stdin=inp,stdout=output)
                (oldfile.with_suffix('.exit')).write_text(str(old['exit_code']))
            old_ok=(oldfile.with_suffix('.exit')).read_text()=='0' and actual_hash==sha(oldfile)
            row=dict(config_hash=h,experiment=cfg['experiment'],workload=cfg['workload'],variant=cfg['variant'],workers=cfg['workers'],queue=cfg['queue'],status='MATCH' if valid else 'INVALID',valid=valid,exit_code=r['exit_code'],gnu_exit_code=0,sha256=actual_hash,gnu_sha256=expected,cmp_exit=cmp['exit_code'],original_match=old_ok,stderr_log='logs/'+log,reason='' if valid else 'nonzero exit/timeout or differs from GNU')
        if row['status']=='MATCH' and actual.exists(): actual.unlink()
        append_csv(self.out/'correctness.csv',row);self.correct[h]=row
        return row

    def measure(self,configs,repeats,diagnostics=False):
        valid=[]
        for cfg in configs:
            row=self.check(cfg)
            if str(row['valid'])!='True':continue
            valid.append(cfg)
        completed={(r['config_hash'],int(r['repeat'])) for r in self.raw if r['status']=='OK'}
        attempted={(r['config_hash'],int(r['repeat'])) for r in self.raw}
        rng=random.Random(20261205)
        with open(os.devnull,'wb') as sink:
            for cfg in valid:
                if not any((cfg['config_hash'],i) in completed for i in range(repeats)):
                    r=self.invoke(cfg,sink)
                    if r['exit_code'] or r['timeout']:
                        log=cfg['config_hash']+'_warmup_error.log';(self.out/'logs'/log).write_bytes(r['stderr'])
                        tags={k:cfg[k] for k in ('config_hash','experiment','workload','variant','workers','queue','batch_size','target_bytes','block','bytes')}
                        failed=dict(**tags,repeat=-1,status='WARMUP_ERROR',valid=True,exit_code=r['exit_code'],elapsed_s=r['elapsed_s'],user_s='',sys_s='',peak_rss_kib='',throughput_mib_s='',stderr_log='logs/'+log)
                        append_csv(self.out/'raw.csv',failed);self.raw.append(failed)
                        raise RuntimeError('Warmup failed: '+cfg['config_hash'])
            for repeat in range(repeats):
                order=list(valid);rng.shuffle(order)
                for cfg in order:
                    key=(cfg['config_hash'],repeat)
                    if key in completed:continue
                    if key in attempted:continue  # retain failed attempt; no implicit retry/ranking
                    r=self.invoke(cfg,sink,timed=True)
                    log=cfg['config_hash']+'_r%d.log'%repeat
                    (self.out/'logs'/log).write_bytes(r['stderr'])
                    status='TIMEOUT' if r['timeout'] else 'ERROR' if r['exit_code'] else 'OK'
                    tags={k:cfg[k] for k in ('config_hash','experiment','workload','variant','workers','queue','batch_size','target_bytes','block','bytes')}
                    row=dict(**tags,repeat=repeat,status=status,valid=True,exit_code=r['exit_code'],elapsed_s=r['elapsed_s'],user_s=r['user_s'],sys_s=r['sys_s'],peak_rss_kib=r['peak_rss_kib'],throughput_mib_s=cfg['bytes']/1024**2/r['elapsed_s'],stderr_log='logs/'+log)
                    append_csv(self.out/'raw.csv',row);self.raw.append(row)
                    if status!='OK':print('FAILED',cfg['experiment'],cfg['workload'],cfg['variant'],status,flush=True)
                print('%s %s repeat %d/%d'%(configs[0]['experiment'],configs[0]['workload'],repeat+1,repeats),flush=True)
            if diagnostics:
                for cfg in valid:
                    if cfg['variant'] in ('G','O') or cfg['variant'].startswith('GP'):continue
                    for repeat in range(self.a.diagnostic_repeats):
                        key=(cfg['config_hash'],repeat)
                        if key in self.diag_done:continue
                        r=self.invoke(cfg,sink,extra=['--stats-detail'])
                        if r['exit_code'] or r['timeout']:raise RuntimeError('Diagnostic failed')
                        m=json.loads(r['stderr']);ws=m['workers']
                        if m['submitted']!=m['claimed'] or m['claimed']!=m['written'] or sum(w['tasks'] for w in ws)!=m['tasks']:
                            raise RuntimeError('Diagnostic counters invalid')
                        tags={k:cfg[k] for k in ('config_hash','experiment','workload','variant','workers','queue','batch_size','target_bytes')}
                        scalars={k:v for k,v in m.items() if not isinstance(v,(dict,list)) and k!='scheduler'}
                        formats=[w['worker_format_ns'] for w in ws]
                        row=dict(**tags,repeat=repeat,**scalars,format_imbalance_max_over_mean=max(formats)/statistics.mean(formats) if any(formats) else 0,
                                 workers_with_tasks=sum(w['tasks']>0 for w in ws),dispatch_idle_mean=statistics.mean(w['dispatch_idle_ratio'] for w in ws))
                        append_csv(self.out/'diagnostics.csv',row);self.diags.append(row);self.diag_done.add(key)
                        with (self.out/'diagnostics.jsonl').open('a') as f:f.write(json.dumps(dict(**tags,repeat=repeat,metrics=m))+'\n')
                        for worker in ws:
                            entry=dict(**tags,repeat=repeat,**worker);append_csv(self.out/'workers.csv',entry)

    def gp_partition_probe(self,cfg):
        if not self.parallel:return
        path=self.out/'joblogs'/(cfg['config_hash']+'.tsv')
        if path.exists():return
        with open(os.devnull,'wb') as sink:r=self.invoke(cfg,sink,joblog=path)
        jobs=[]
        if path.exists():
            with path.open(newline='') as f:jobs=list(csv.DictReader(f,delimiter='\t'))
        events=[]
        for j in jobs:
            start=float(j['Starttime']);end=start+float(j['JobRuntime']);events.extend([(start,1),(end,-1)])
        active=peak=0
        for _,delta in sorted(events,key=lambda x:(x[0],x[1])):active+=delta;peak=max(peak,active)
        (self.out/'logs'/(cfg['config_hash']+'_jobs.json')).write_text(json.dumps(dict(exit_code=r['exit_code'],jobs=len(jobs),peak_concurrent_jobs=peak,
            job_exit_codes=[j.get('Exitval') for j in jobs],stderr=r['stderr'].decode(errors='replace')),indent=2)+'\n')

    def boundaries(self,configs):
        fields=['sequence','first_task','last_task','tasks','start','end','bytes']
        rows=[]
        for cfg in configs:
            if str(self.check(cfg)['valid'])!='True':continue
            log=self.out/'boundary_logs'/(cfg['config_hash']+'.csv')
            result_file=log.with_suffix('.json')
            if result_file.exists():rows.append(json.loads(result_file.read_text()));continue
            with open(os.devnull,'wb') as sink:r=self.invoke(cfg,sink,extra=['--stats-detail'],boundary=log)
            if r['exit_code']:raise RuntimeError('Boundary diagnostic failed')
            m=json.loads(r['stderr'])
            with log.open() as f:records=[list(map(int,line.split(','))) for line in f]
            assert len(records)==m['submitted'] and all(row[0]==i for i,row in enumerate(records))
            sizes=[row[3] for row in records]
            row=dict(config_hash=cfg['config_hash'],workload=cfg['workload'],variant=cfg['variant'],workers=cfg['workers'],queue=cfg['queue'],
                     batches=len(records),boundary_sha256=sha(log),tasks_mean=statistics.mean(sizes),tasks_q25=quantile(sizes,.25),
                     tasks_q75=quantile(sizes,.75),tasks_max=max(sizes),tiers=m['budget_tier_counts'],
                     fields=fields,note='separate instrumented probe; not an off-run trace')
            result_file.write_text(json.dumps(row,indent=2)+'\n');rows.append(row)
        write_csv(self.out/'boundary_signatures.csv',rows)

    def summarize(self):
        groups=collections.defaultdict(list)
        for r in read_csv(self.out/'raw.csv'):
            if r['status']=='OK' and self.correct[r['config_hash']]['status']=='MATCH':groups[r['config_hash']].append(r)
        summary=[]
        med={h:statistics.median(float(r['elapsed_s']) for r in rows) for h,rows in groups.items()}
        def ref(experiment,workload,variant,workers):
            return next((med[h] for h,rows in groups.items() if (rows[0]['experiment'],rows[0]['workload'],rows[0]['variant'],int(rows[0]['workers']))==(experiment,workload,variant,workers)),None)
        for h,rows in groups.items():
            r=rows[0];values=[float(x['elapsed_s']) for x in rows];elapsed=med[h]
            g=ref(r['experiment'],r['workload'],'G',1);own=ref(r['experiment'],r['workload'],r['variant'],1);old=ref(r['experiment'],r['workload'],'O',int(r['workers']))
            summary.append(dict(**{k:r[k] for k in ('config_hash','experiment','workload','variant','workers','queue','batch_size','target_bytes','block','bytes')},
                                samples=len(values),median_elapsed_s=elapsed,q25_elapsed_s=quantile(values,.25),q75_elapsed_s=quantile(values,.75),
                                stdev_elapsed_s=statistics.stdev(values) if len(values)>1 else 0,
                                throughput_mib_s=float(r['bytes'])/1024**2/elapsed,
                                median_peak_rss_kib=statistics.median(float(x['peak_rss_kib']) for x in rows if x['peak_rss_kib']!='') if any(x['peak_rss_kib']!='' for x in rows) else '',
                                process_cpu_cores_mean=statistics.mean((float(x['user_s'])+float(x['sys_s']))/float(x['elapsed_s']) for x in rows if x['user_s']!=''),
                                speedup_vs_gnu=g/elapsed if g else '',relative_speedup=own/elapsed if own else '',
                                worker_efficiency=own/elapsed/int(r['workers']) if own else '',optimization_speedup=old/elapsed if old else ''))
        write_csv(self.out/'summary.csv',summary)
        plan=[]
        for h,r in {r['config_hash']:r for r in self.planned}.items():
            correctness=self.correct.get(h,{})
            samples=sum(x['config_hash']==h and x['status']=='OK' for x in read_csv(self.out/'raw.csv'))
            plan.append(dict(**r,correctness=correctness.get('status','NOT_CHECKED'),timed_samples=samples,reason=correctness.get('reason','')))
        write_csv(self.out/'planned.csv',plan)
        self.meta['last_completed_at']=datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.meta['timed_rows']=len(read_csv(self.out/'raw.csv'));self.meta['valid_summary_groups']=len(summary)
        self.meta['blocked_or_invalid']=sum(r['status']!='MATCH' for r in self.correct.values());self.save_meta()

    def make_plan(self):
        if 'fixtures' in self.a.sections:
            for work in ('empty','eof','ascii','indent_fixture','tab_fixture','mixed_tabs','long_fixture'):
                for v in ('G','GP','O','S','F','Z','Q','A'): self.config('fixtures',work,v,1 if v=='G' else 4)
        if 'overall' in self.a.sections:
            for kind in ('short','uniform','mixed','skewed'):
                self.config('overall','main_'+kind,'G')
                for w in self.a.workers:
                    for v in ('GP','O','S','F','A'):self.config('overall','main_'+kind,v,w)
                    if w in (4,8):
                        for v in ('Z','Q'):self.config('overall','main_'+kind,v,w)
        if 'policy' in self.a.sections:
            for kind in ('short','uniform','mixed','skewed'):
                for w in (4,8):
                    for v in ('S','F','Z','Q','A'):self.config('policy','aux_'+kind,v,w,32)
        if 'capacity' in self.a.sections:
            for kind in ('short','mixed','skewed'):
                for v in ('F','A'):
                    for q in (4,8,16,32,64):self.config('capacity','aux_'+kind,v,4,q)
        if 'partition' in self.a.sections:
            for work in ('indent','blank_control','continuous'):
                self.config('partition',work,'G')
                for w in (4,8):
                    for v in ('GP','O','S','F','A'):self.config('partition',work,v,w)
        if 'boundaries' in self.a.sections:
            for kind in ('short','uniform','mixed','skewed'):
                for v in ('F','Z','Q','A'):self.config('boundaries','aux_'+kind,v,4,32)

    def run(self):
        self.prepare()
        if self.a.prepare_only:return
        self.inputs()
        self.make_plan()
        self.summarize()
        if 'fixtures' in self.a.sections:
            for workload in ('empty','eof','ascii','indent_fixture','tab_fixture','mixed_tabs','long_fixture'):
                for variant in ('G','GP','O','S','F','Z','Q','A'):self.check(self.config('fixtures',workload,variant,workers=1 if variant=='G' else 4))
        if 'overall' in self.a.sections:
            for kind in ('short','uniform','mixed','skewed'):
                work='main_'+kind;configs=[self.config('overall',work,'G')]
                for w in self.a.workers:
                    configs.extend(self.config('overall',work,v,w) for v in ('GP','O','S','F','A'))
                    if w in (4,8):configs.extend(self.config('overall',work,v,w) for v in ('Z','Q'))
                self.measure(configs,self.a.repeats)
                for cfg in configs:
                    if cfg['variant'].startswith('GP') and str(self.check(cfg)['valid'])=='True':self.gp_partition_probe(cfg)
                self.summarize()
        if 'policy' in self.a.sections:
            for kind in ('short','uniform','mixed','skewed'):
                configs=[self.config('policy','aux_'+kind,v,w,32) for w in (4,8) for v in ('S','F','Z','Q','A')]
                self.measure(configs,self.a.repeats,diagnostics=True);self.summarize()
        if 'capacity' in self.a.sections:
            for kind in ('short','mixed','skewed'):
                configs=[self.config('capacity','aux_'+kind,v,4,q) for v in ('F','A') for q in (4,8,16,32,64)]
                self.measure(configs,self.a.repeats,diagnostics=True);self.summarize()
        if 'partition' in self.a.sections:
            for work in ('indent','blank_control','continuous'):
                configs=[self.config('partition',work,'G')]
                for w in (4,8):configs.extend(self.config('partition',work,v,w) for v in ('GP','O','S','F','A'))
                self.measure(configs,self.a.repeats,diagnostics=True)
                for cfg in configs:
                    if cfg['variant']=='GP' and str(self.check(cfg)['valid'])=='True':self.gp_partition_probe(cfg)
                self.summarize()
        if 'boundaries' in self.a.sections:
            configs=[self.config('boundaries','aux_'+kind,v,4,32) for kind in ('short','uniform','mixed','skewed') for v in ('F','Z','Q','A')]
            self.boundaries(configs)
        self.summarize()
        print('Results:',self.out,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=pathlib.Path,required=True)
    p.add_argument('--mode',choices=['smoke','presentation','full'],default='presentation')
    p.add_argument('--resume',action='store_true')
    p.add_argument('--prepare-only',action='store_true')
    p.add_argument('--size-mib',type=int)
    p.add_argument('--aux-size-mib',type=int)
    p.add_argument('--repeats',type=int)
    p.add_argument('--workers',type=int,nargs='+')
    p.add_argument('--diagnostic-repeats',type=int)
    p.add_argument('--sections',nargs='+',choices=['fixtures','overall','policy','capacity','partition','boundaries'],default=['fixtures','overall','policy','capacity','partition','boundaries'])
    a=p.parse_args()
    a.size_mib=(1 if a.mode=='smoke' else 100) if a.size_mib is None else a.size_mib
    a.aux_size_mib=(1 if a.mode=='smoke' else 16) if a.aux_size_mib is None else a.aux_size_mib
    a.repeats=(2 if a.mode=='smoke' else 10) if a.repeats is None else a.repeats
    a.workers=a.workers or ([1,4] if a.mode=='smoke' else [1,4,8,16] if a.mode=='presentation' else [1,2,4,8,16])
    a.diagnostic_repeats=(1 if a.mode=='smoke' else 3) if a.diagnostic_repeats is None else a.diagnostic_repeats
    if min(a.size_mib,a.aux_size_mib,a.repeats,a.diagnostic_repeats,*a.workers)<1 or a.repeats<2:p.error('positive sizes/workers; at least two repeats')
    Campaign(a).run()


if __name__=='__main__':main()
