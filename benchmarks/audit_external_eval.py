#!/usr/bin/env python3
"""Audit external-v1 frozen artifacts and each eligible timing sample."""
import argparse
import collections
import json
import pathlib
import csv
from run_final_eval import read_csv,sha,identity
from run_external_eval import concurrency

def audit(out):
    meta=json.loads((out/'metadata.json').read_text());inputs=json.loads((out/'input_manifest.json').read_text())
    planned=read_csv(out/'planned.csv');checks=read_csv(out/'correctness.csv');raw=read_csv(out/'raw.csv');summary=read_csv(out/'summary.csv')
    for name,digest in meta['source_hashes'].items():assert sha(out/'build/latest'/name)==digest,name
    for name,digest in meta['harness_hashes'].items():assert sha(out/'build/harness'/name)==digest,name
    for name,digest in meta['binary_hashes'].items():assert sha(out/'build'/name/'parallel_fmt')==digest,name
    for name,v in inputs.items():assert sha(out/v['path'])==v['sha256'],name
    for name,v in meta['tools'].items():
        if v['path']:assert sha(v['path'])==v['sha256'],name
    byid={r['config_hash']:r for r in checks};config={r['config_hash']:r for r in planned};seen=set();counts=collections.Counter()
    for c in planned:
        tags={k:v for k,v in c.items() if k!='config_hash'}
        for k in ('workers','queue','bytes'):tags[k]=int(tags[k])
        assert identity(dict(**tags,binaries=meta['binary_hashes'],tools=meta['tools'],flags=meta['flags'],recend='\n\n'))==c['config_hash']
    for r in raw:
        key=(r['config_hash'],int(r['repeat']));assert key not in seen,key;seen.add(key)
        assert r['config_hash'] in config and byid[r['config_hash']]['status']=='MATCH'
        for field in ('experiment','workload','variant','workers','queue','block','bytes','input_sha256'):
            assert r[field]==config[r['config_hash']][field],field
        assert (out/r['stderr_log']).exists()
        assert r['input_sha256']==inputs[r['workload']]['sha256']
        assert float(r['elapsed_s'])>0
        if r['status']=='OK':assert int(r['exit_code'])==0;counts[r['config_hash']]+=1
        if r['variant'].startswith('GP'):assert r['peak_rss_kib']=='' and r['user_s']=='' and r['sys_s']==''
    for r in summary:
        assert int(r['samples'])==counts[r['config_hash']]
        assert byid[r['config_hash']]['status']=='MATCH'
    missing=[]
    for c in planned:
        if c['experiment']=='fixtures' or byid.get(c['config_hash'],{}).get('status')!='MATCH':continue
        expected=int(meta['args']['pilot_repeats'] if c['experiment']=='pilot' else meta['args']['repeats'])
        indices={int(r['repeat']) for r in raw if r['config_hash']==c['config_hash'] and r['status']=='OK'}
        if counts[c['config_hash']]!=expected or indices!=set(range(expected)):
            missing.append(dict(config_hash=c['config_hash'],expected=expected,actual=counts[c['config_hash']]))
    diagnostics=read_csv(out/'diagnostics.csv');gp_logs=0
    for d in diagnostics:
        assert d['status']=='OK',d['config_hash']
        if d['variant'].startswith('GP'):
            with (out/'gp_jobs'/(d['config_hash']+'.tsv')).open(newline='') as f:jobs=list(csv.DictReader(f,delimiter='\t'))
            assert len(jobs)==int(d['gp_jobs'])
            assert concurrency(jobs)==int(d['observed_max_concurrency'])
            assert all(int(j['Exitval'])==0 and int(j['Signal'])==0 for j in jobs)
            gp_logs+=1
        else:
            m=json.loads((out/'diagnostics'/(d['config_hash']+'.json')).read_text())
            assert m['spool_ns']==0 and m['submitted']==m['claimed']==m['written']==int(d['batches'])
            assert sum(w['tasks'] for w in m['workers'])==m['tasks']==int(d['parser_tasks'])
            assigned=sum(w['tasks']>0 for w in m['workers'])
            assert (0 if m.get('inline_execution') else assigned)==int(d['workers_assigned'])
            if d.get('executors_assigned'):assert assigned==int(d['executors_assigned'])
            if d.get('worker_threads'):assert m.get('worker_threads',len(m['workers']))==int(d['worker_threads'])
    result=dict(provenance='PASS',raw_rows=len(raw),summary_rows=len(summary),correctness=dict(collections.Counter(r['status'] for r in checks)),missing=missing,
                profile=meta['profile'],diagnostics=len(diagnostics),gp_joblogs=gp_logs,gp_cpu_memory='omitted; scope not validated')
    (out/'audit.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
    if missing:raise SystemExit(1)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',type=pathlib.Path);a=p.parse_args();audit(a.directory.resolve())
