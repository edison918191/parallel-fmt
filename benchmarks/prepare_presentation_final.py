#!/usr/bin/env python3
"""Audit archived cohorts and prepare traceable presentation figure data.

No runtime source edits and no timed experiments. Output must be a prepared new
presentation directory (with provenance/start.json), or an empty new directory.
"""
import argparse
import collections
import csv
import hashlib
import json
import pathlib
import shutil
import statistics
import subprocess
import datetime

ROOT = pathlib.Path(__file__).resolve().parents[1]
OPT = 'benchmarks/runs/20261206_optimization'
HIST = 'benchmarks/final_eval/20261205_01'
PART = 'benchmarks/final_eval/20261205_07_gp_partition_matched'
STATIC = 'benchmarks/phase2/20261204_01/static_comparison'


def sha(path):
    h = hashlib.sha256()
    with pathlib.Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def write(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def quantile(values, q):
    values = sorted(values)
    i = (len(values)-1)*q
    lo = int(i)
    return values[lo] + (values[min(lo+1, len(values)-1)]-values[lo])*(i-lo)


class Evidence:
    def __init__(self, out):
        self.out = out
        self.cache = {}
        self.manifest = []
        self.audit = []
        self.excluded = []
        self.selected = {}
        self.verified_inputs = {}

    def load(self, campaign):
        if campaign in self.cache:
            return self.cache[campaign]
        folder = ROOT / campaign
        meta = json.loads((folder/'metadata.json').read_text())
        data = {name: read(folder/(name+'.csv')) for name in ('raw', 'summary', 'correctness')}
        data['meta'] = meta
        env = folder/'environment.json'
        if not env.exists():env = folder.parent/'environment.json'
        assert env.exists(), env
        data['environment_path'] = str(env.relative_to(ROOT))
        target = self.out/'provenance'/campaign.replace('/', '__')
        target.mkdir(exist_ok=True)
        for name in ('raw.csv', 'summary.csv', 'correctness.csv', 'metadata.json',
                     'input_manifest.json', 'inputs.json', 'diagnostics.csv', 'workers.csv',
                     'variants.csv', 'reused_static_correctness.csv', 'environment.json'):
            path = folder/name
            if path.exists():
                shutil.copy2(path, target/name)
                self.selected[str(path.relative_to(ROOT))] = sha(path)
        if 'variants' in meta:
            for v in meta['variants']:
                path = pathlib.Path(v['binary'])
                assert sha(path) == v['sha256'], path
                for name, digest in v['sources'].items():
                    assert sha(path.parent/name) == digest, name
            data['inputs'] = json.loads((folder/'inputs.json').read_text())
        elif (folder/'input_manifest.json').exists():
            data['inputs'] = json.loads((folder/'input_manifest.json').read_text())
        else:
            data['inputs'] = {r['workload']: r for r in meta['inputs']}
        env_path = ROOT/data['environment_path']
        shutil.copy2(env_path, target/'environment.json')
        self.selected[data['environment_path']] = sha(env_path)
        for r in data['correctness']:
            if r.get('status') not in (None, 'MATCH'):
                self.excluded.append(dict(campaign=campaign, record_type='correctness', **r))
        for r in data['raw']:
            if r.get('status', 'OK') != 'OK' or r.get('valid', 'True') != 'True':
                self.excluded.append(dict(campaign=campaign, record_type='timing', **r))
        for name, digest in meta.get('binary_hashes', {}).items():
            path = folder/name if '/' in name else folder/'build'/name/'parallel_fmt'
            assert path.exists() and sha(path) == digest, path
        if campaign == STATIC:
            assert sha(ROOT/HIST/'build/latest/parallel_fmt') == meta['binary_sha256']
        self.cache[campaign] = data
        return data

    def point(self, campaign, label, **where):
        data = self.load(campaign)
        match = lambda r: all(str(r.get(k, '')) == str(v) for k, v in where.items())
        raw = [r for r in data['raw'] if match(r) and r.get('status', 'OK') == 'OK'
               and r.get('valid', 'True') == 'True' and r.get('exit_code', '0') == '0']
        assert raw, (campaign, where)
        config = raw[0].get('config_hash')
        if config:
            assert len({r['config_hash'] for r in raw}) == 1, where
            checks = [r for r in data['correctness'] if r.get('config_hash') == config]
        else:
            checks = [r for r in data['correctness'] if all(str(r.get(k, '')) == str(v)
                      for k, v in where.items() if k != 'detail')]
        assert checks and all(r.get('status', 'MATCH') == 'MATCH'
                              and r.get('correct', 'True') == 'True' for r in checks), where
        summary = [r for r in data['summary'] if match(r) and (not config or r['config_hash'] == config)]
        assert len(summary) == 1, (where, len(summary))
        summary = summary[0]
        values = [float(r['elapsed_s']) for r in raw]
        expected = float(summary.get('median_s', summary.get('median_elapsed_s')))
        assert abs(statistics.median(values)-expected) < 1e-12
        assert len(raw) == int(summary.get('n', summary.get('samples')))
        assert sorted(int(r['repeat']) for r in raw) == list(range(len(raw)))
        for q, key in ((.25, 'q25'), (.75, 'q75')):
            expected_q = float(summary.get(key+'_s', summary.get(key+'_elapsed_s')))
            assert abs(quantile(values, q)-expected_q) < 1e-12
        rss = [float(r.get('rss_kib', r.get('peak_rss_kib', ''))) for r in raw
               if r.get('rss_kib', r.get('peak_rss_kib', ''))]
        workload = where['workload']
        info = data['inputs'][workload]
        meta = data['meta']
        input_key = (campaign, workload)
        if input_key not in self.verified_inputs:
            if 'variants' in meta:
                input_path = pathlib.Path(meta['args']['inputs'])/('%s_%d_%d.txt' % (workload, meta['args']['seed'], meta['args']['size_mib']))
            elif 'path' in info:
                input_path = ROOT/campaign/info['path']
            else:
                # The old diagnostics harness used temporary inputs. The later
                # GNU-rechecked historical campaign retained the exact same bytes.
                peer = json.loads((ROOT/HIST/'input_manifest.json').read_text())['aux_'+workload]
                assert peer['sha256'] == info['sha256'] and peer['bytes'] == info['bytes']
                input_path = ROOT/HIST/peer['path']
            assert input_path.stat().st_size == info['bytes'] and sha(input_path) == info['sha256']
            self.verified_inputs[input_key] = str(input_path.relative_to(ROOT))
        variant = where.get('variant', '')
        binary = ''
        if 'variants' in meta:
            v = next(v for v in meta['variants'] if v['name'] == variant)
            flags = ' '.join(v.get('build', [])) or ('GNU external tool' if v.get('kind') else 'O2; baseline Makefile + manifest')
            binary = v['sha256']
            seed = meta['args']['seed']
            w = int(where['workers'])
            queue = 2*w if where.get('mode') != 'reference' else 0
            batch = '' if where.get('mode') == 'reference' else 128 if variant == 'throughput_k128' else 32
            mode = where.get('mode')
        else:
            flags = meta.get('compiler_flags', ' '.join(meta.get('flags', [])))
            if not flags:
                flags = 'O2; frozen phase2 binary; linked provenance in reused_static_correctness.csv'
            seed = info.get('seed')
            queue = raw[0].get('queue')
            batch = raw[0].get('batch_size', 32 if variant in ('F', 'A') else '')
            mode = where.get('mode', {'F': 'fixed', 'A': 'adaptive', 'S': 'single', 'Z': 'size', 'Q': 'queue'}.get(variant, 'reference'))
            hashes = meta.get('binary_hashes', meta.get('binary_sha256', ''))
            binary = json.dumps(hashes, sort_keys=True)
        if 'variants' in meta:
            source_hashes = v['sources']
        elif campaign == STATIC:
            binary = meta['binary_sha256']
            source_hashes = json.loads((ROOT/HIST/'metadata.json').read_text())['source_hashes']
        elif variant == 'G' or variant.startswith('GP'):
            source_hashes = {}
            tool_name = 'parallel' if variant.startswith('GP') else 'fmt'
            binary = meta['tools'][tool_name].get('sha256', '')
            if not binary and (ROOT/campaign/'variants.csv').exists():
                binary = next(x['binary_sha256'] for x in read(ROOT/campaign/'variants.csv') if x['id']==variant)
            flags = 'installed external executable; no project compiler flags'
        elif variant == 'O':
            source_hashes = {p.name:sha(p) for p in (ROOT/campaign/'build/original').iterdir() if p.suffix in ('.c','.h')}
            binary = meta['binary_hashes'].get('build/original/parallel_fmt',meta['binary_hashes'].get('original',''))
        else:
            source_hashes = meta['source_hashes']
            binary = meta['binary_hashes'].get('build/latest/parallel_fmt',meta['binary_hashes'].get('latest',''))
        row = dict(label=label, workload=workload, variant=variant, workers=where.get('workers'),
                   mode=mode, queue=queue, batch_size=batch, target_bytes=raw[0].get('target_bytes', 16384 if mode in ('size','adaptive','queue','fixed','single') else ''), scheduler=where.get('scheduler','dynamic' if mode != 'reference' else ''), bytes=int(raw[0]['bytes']), seed=seed,
                   n=len(raw), median_s=statistics.median(values), q25_s=quantile(values,.25),
                   q75_s=quantile(values,.75), rss_mib=statistics.median(rss)/1024 if rss else '',
                   rss_q25_mib=quantile(rss,.25)/1024 if rss else '', rss_q75_mib=quantile(rss,.75)/1024 if rss else '',
                   throughput_mib_s=int(raw[0]['bytes'])/1024**2/statistics.median(values),
                   campaign=campaign, config_hash=config or json.dumps(where, sort_keys=True))
        self.manifest.append(dict(**row, input_sha256=info['sha256'], input_path_verified=self.verified_inputs[input_key], width=80,
                                  block=raw[0].get('block', '4M' if variant == 'gp_4M' else ''),
                                  binary_sha256=binary, compiler_flags=flags, eligibility='MATCH; successful complete raw repeats',
                                  raw_path=campaign+'/raw.csv', raw_sha256=sha(ROOT/campaign/'raw.csv'),
                                  correctness_path=campaign+'/correctness.csv',
                                  metadata_path=campaign+'/metadata.json', environment_path=data['environment_path'],
                                  source_hashes=json.dumps(source_hashes,sort_keys=True),
                                  baseline_tool_versions=json.dumps(meta.get('tools',meta.get('gnu',{})),sort_keys=True),
                                  timing_method='perf_counter wall; GNU time wrapper; seekable stdin; /dev/null stdout',
                                  diagnostic_scope='timing stats off; GNU time RSS process only; GP RSS omitted'))
        self.audit.append(dict(campaign=campaign, config=row['config_hash'], status='PASS', n=len(raw)))
        return row

    def figure(self, name, rows):
        if name == 'F09_correctness':
            for row in rows:
                self.manifest.append(dict(figures=name, label=row['label'], n=row['n'],
                    raw_path=row['source'], raw_sha256=sha(ROOT/row['source']),
                    width='40/80/120', eligibility='paired exact-output correctness; no timing',
                    campaign='benchmarks/final_eval/20261205_02_gp', config_hash=row['label']))
        write(self.out/'source_data'/(name+'.csv'), rows)
        for item in self.manifest:
            if any(item['campaign'] == r.get('campaign') and item['config_hash'] == r.get('config_hash') for r in rows):
                item['figures'] = ','.join(sorted(set(filter(None, item.get('figures','').split(','))) | {name}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=pathlib.Path)
    parser.add_argument('--refresh', action='store_true', help='Replace generated package data only')
    args = parser.parse_args()
    out = args.output.resolve()
    for name in ('source_data', 'provenance'):
        (out/name).mkdir(parents=True, exist_ok=True)
    start = out/'provenance/start.json'
    if not start.exists():
        git = subprocess.run(['git','rev-parse','HEAD'],cwd=ROOT,capture_output=True,text=True)
        dirty = subprocess.run(['git','status','--short'],cwd=ROOT,capture_output=True,text=True)
        start.write_text(json.dumps(dict(started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            revision=git.stdout.strip() if git.returncode == 0 else 'unavailable',
            dirty_status=dirty.stdout if dirty.returncode == 0 else 'unavailable',
            runtime_source_hashes={p.name:sha(p) for p in [*ROOT.glob('*.c'),*ROOT.glob('*.h'),ROOT/'Makefile']},
            binary_hashes={p.name:sha(p) for p in [ROOT/'parallel_fmt',ROOT/'parallel_fmt_fast'] if p.exists()}),indent=2)+'\n')
    assert args.refresh or not (out/'EVIDENCE_MANIFEST.csv').exists(), 'Use --refresh to replace generated package data'
    e = Evidence(out)
    kinds = ('short', 'uniform', 'mixed', 'skewed')
    rows = []
    for k in kinds:
        for v, w, m, label in [('gnu',1,'reference','GNU fmt'), ('gp_4M',8,'reference','GNU Parallel 4M'),
                              ('baseline',8,'fixed','Before runtime'), ('final_o2',8,'fixed','Final Fixed32')]:
            rows.append(e.point(OPT+'/heldout',label,workload=k,variant=v,workers=w,mode=m))
    for k in kinds:
        rs = [r for r in rows if r['workload'] == k]
        g, gp, before = [r['median_s'] for r in rs[:3]]
        for r in rs:
            r.update(speedup_gnu=g/r['median_s'], speedup_gp=gp/r['median_s'], speedup_before=before/r['median_s'])
    e.figure('F01_overall',rows)
    rows = [e.point(HIST,label,experiment='overall',workload='main_short',variant=v,workers=w)
            for v,w,label in [('G',1,'GNU'),('O',8,'Basic pool'),('S',8,'Refactored single'),('F',8,'Fixed32')]]
    for r in rows:r['panel']='Historical pre-Tab-fix / seed42'
    for v,label in [('baseline','Before runtime'),('final_o2','Final Fixed32')]:
        r=e.point(OPT+'/heldout',label,workload='short',variant=v,workers=8,mode='fixed')
        r['panel']='Post-Tab-fix / seed43';rows.append(r)
    e.figure('F02_progression',rows)
    rows=[]
    for k in kinds:
        points=[e.point(OPT+'/scaling',k,workload=k,variant='final_o2',workers=w,mode='fixed') for w in (1,2,4,8,16)]
        t1=points[0]['median_s']
        for r in points:r.update(relative_speedup=t1/r['median_s'],efficiency=t1/r['median_s']/int(r['workers']))
        rows.extend(points)
    e.figure('F03_scaling',rows)
    rows=[];diag=read(ROOT/PART/'diagnostics.csv')
    for k in ('blank_control','indent','continuous'):
        for v,w,label in [('G',1,'GNU'),('GP-pipepart-tuned',8,'GP pipepart 4M'),('F',8,'Pre-runtime Fixed32')]:
            r=e.point(PART,label,experiment='partition_matched',workload=k,variant=v,workers=w)
            probes=[x for x in diag if x['config_hash']==r['config_hash']]
            if probes:r.update({key:probes[0].get(key,'') for key in ('parser_tasks','gp_jobs','workers_assigned','observed_max_concurrency')})
            rows.append(r)
    e.figure('F04_partition',rows)
    rows=[]
    for k in kinds:
        for v,label in [('S','Single'),('F','Fixed32'),('Z','Size32'),('Q','Queue16'),('A','Adaptive32')]:
            rows.append(e.point(HIST,label,experiment='policy',workload='aux_'+k,variant=v,workers=8))
    e.figure('F05_batching',rows)
    rows=[]
    for k in kinds:
        for m in ('fixed','adaptive'):
            for v,label in [('baseline','Before'),('final_o2','Final')]:
                rows.append(e.point(OPT+'/heldout',label,workload=k,variant=v,workers=8,mode=m))
    for r in rows:
        before=next(x['rss_mib'] for x in rows if x['workload']==r['workload'] and x['mode']==r['mode'] and x['variant']=='baseline')
        r['rss_reduction_percent']=(before-r['rss_mib'])/before*100
    e.figure('F06_memory',rows)
    rows=[];workers=read(ROOT/STATIC/'workers.csv')
    proof=read(ROOT/HIST/'reused_static_correctness.csv')
    for k in kinds:
        for scheduler in ('dynamic','static'):
            r=e.point(STATIC,scheduler,workload=k,scheduler=scheduler,mode='fixed',workers=8,detail=0)
            assert any(x['status']=='MATCH' and x['workload']==k and x['scheduler']==scheduler and x['mode']=='fixed' and x['workers']=='8' for x in proof)
            probes=[x for x in workers if x['workload']==k and x['scheduler']==scheduler and x['mode']=='fixed' and x['workers']=='8']
            values=[]
            for repeat in sorted({x['repeat'] for x in probes}):
                busy=[float(x['worker_format_ns']) for x in probes if x['repeat']==repeat]
                values.append(max(busy)/statistics.mean(busy))
            r.update(imbalance=statistics.median(values),imbalance_min=min(values),imbalance_max=max(values),diagnostic_n=len(values))
            rows.append(r)
    e.figure('F07_scheduling',rows)
    rows=[];diag=read(ROOT/HIST/'diagnostics.csv')
    for q in (4,8,16,32,64):
        r=e.point(HIST,'Fixed32',experiment='capacity',workload='aux_mixed',variant='F',workers=4,queue=q)
        values=[float(x['hol_wait_ns'])/1e6 for x in diag if x['config_hash']==r['config_hash']]
        r.update(hol_ms=statistics.median(values),hol_min=min(values),hol_max=max(values),diagnostic_n=len(values));rows.append(r)
    e.figure('F08_writer',rows)
    paired=read(ROOT/'benchmarks/final_eval/20261205_02_gp/tab_paired_correctness.csv')
    e.figure('F09_correctness',[dict(label=label,n=len(paired),match=sum(r[key]=='MATCH' for r in paired),invalid=sum(r[key]!='MATCH' for r in paired),source='benchmarks/final_eval/20261205_02_gp/tab_paired_correctness.csv') for key,label in [('before','Before Tab fix'),('after','After Tab fix')]])
    e.selected['benchmarks/final_eval/20261205_02_gp/tab_paired_correctness.csv']=sha(ROOT/'benchmarks/final_eval/20261205_02_gp/tab_paired_correctness.csv')
    e.figure('F10_sensitivity',[e.point(OPT+'/heldout',label,workload='short',variant=v,workers=8,mode='fixed') for v,label in [('final_o2','O2 / Fixed32'),('final_o3','O3 / Fixed32'),('throughput_k128','O3 / Fixed128')]])
    e.figure('F11_continuous',[e.point(OPT+'/continuous',label,workload='continuous',variant=v,workers=w,mode=m) for v,w,m,label in [('gnu',1,'reference','GNU'),('baseline',8,'fixed','Before'),('final_o2',8,'fixed','Final (main only)')]])
    e.figure('F12_default_single',[e.point(OPT+'/default_single',label,workload=k,variant=v,workers=4,mode='single') for k in kinds for v,label in [('baseline','Before'),('final_o2','Final')]])
    write(out/'EVIDENCE_MANIFEST.csv',e.manifest)
    write(out/'provenance/excluded_records.csv',e.excluded)
    (out/'provenance/selected_files.json').write_text(json.dumps(e.selected,indent=2)+'\n')
    (out/'provenance/audit.json').write_text(json.dumps({'status':'PASS','selected_points':len(e.audit),'checks':e.audit},indent=2)+'\n')
    inventory=[]
    for p in (ROOT/'benchmarks').rglob('*'):
        if p.is_file() and 'presentation_final' not in p.parts and p.suffix in ('.csv','.json','.md','.py','.c','.h'):
            inventory.append(dict(path=str(p.relative_to(ROOT)),bytes=p.stat().st_size))
    inventory.extend(dict(path=str(p.relative_to(ROOT)),bytes=p.stat().st_size) for p in ROOT.glob('*.md'))
    (out/'provenance/available_evidence.json').write_text(json.dumps(inventory,indent=2)+'\n')
    print('Prepared',len(e.audit),'audited figure points;',len(e.excluded),'excluded records:',out)


if __name__=='__main__':
    main()
