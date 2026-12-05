#!/usr/bin/env python3
"""Validate provenance and GNU equivalence before reusing historical contrasts."""
import argparse
import csv
import hashlib
import json
import os
import pathlib
import subprocess
import tempfile
import argparse as argtypes
import random
import statistics

from run_final_eval import ROOT, BASE, Campaign, sha, read_csv, write_csv, append_csv, quantile


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=pathlib.Path)
    p.add_argument('--measure-overhead',action='store_true',help='5 interleaved off/on samples on the latest binary, separately from rankings')
    p.add_argument('--verify-reuse',action='store_true',help='run GNU cmp checks for historical scheduling/tuning inputs')
    a=p.parse_args();out=a.directory.resolve()
    meta=json.loads((out/'metadata.json').read_text());manifest=json.loads((out/'input_manifest.json').read_text())
    latest=out/'build/latest/parallel_fmt';gnu=meta['tools']['fmt']['path']
    assert sha(latest)==meta['binary_hashes']['build/latest/parallel_fmt']
    for name,value in meta['source_hashes'].items():
        assert sha(ROOT/name)==value, 'Application source changed: '+name
    tool_hashes=json.loads((out/'tool_hashes.json').read_text())
    for name,value in tool_hashes.items():assert sha(value['path'])==value['sha256'], 'Tool changed: '+name
    hashes={key:sha(out/value['path']) for key,value in manifest.items()}
    assert all(hashes[k]==v['sha256'] for k,v in manifest.items())
    inventory=read_csv(out/'variants.csv')
    sources={'P':['parser.c','parser.h'],'TLS':['formatter.c','formatter.h'],
             'S':['parallel_fmt.c','scheduler.c','writer.c'],'F':['scheduler.c','scheduler.h'],
             'Z':['scheduler.c','scheduler.h'],'Q':['scheduler.c','scheduler.h'],'A':['scheduler.c','scheduler.h'],
             'ST':['parallel_fmt.c','scheduler.c','scheduler.h'],'ORDER':['scheduler.c','writer.c'],
             'METRICS':['metrics.c','metrics.h','scheduler.c','writer.c','parallel_fmt.c']}
    rationale={'P':'Create independently formatable candidates from blank lines and indentation; retain context metadata.',
               'TLS':'Avoid shared mutable formatter scratch state across threads; a correctness mechanism, not isolated speedup.',
               'S':'Separate scheduling and ordered retirement while keeping default single-task behavior.',
               'F':'Amortize submit/claim/complete synchronization over adjacent tasks.',
               'Z':'Bound typical batch source bytes and isolate oversized tasks.',
               'Q':'Change task-count cap using runtime queued-batch occupancy.',
               'A':'Change byte budget using queued-batch occupancy; retain independent task formatting.',
               'ST':'Compare deterministic cyclic ownership within the same shared-ring implementation.',
               'ORDER':'Preserve output order with bounded outstanding batches; never disabled for fake speedup.',
               'METRICS':'Explain bottlenecks through optional, separate diagnostic measurements.',
               'G':'External sequential whole-system baseline.', 'GP':'External record-partitioning baseline; real GNU Parallel only.',
               'O':'Measure the pre-refactor Pthreads implementation with Q=2W.'}
    for r in inventory:
        key=r['id'];r['design_rationale']=rationale[key]
        r['source_hashes']=json.dumps({name:meta['source_hashes'][name] for name in sources.get(key,[])},sort_keys=True)
        r['binary_sha256']=tool_hashes['fmt']['sha256'] if key=='G' else meta['binary_hashes']['build/original/parallel_fmt'] if key=='O' else '' if key=='GP' else meta['binary_hashes']['build/latest/parallel_fmt']
        r['commit']=meta['baseline_commit'] if key=='O' else 'working tree based on '+meta['baseline_commit'] if key not in ('G','GP') else 'external tool version in metadata.json'
        if r['binary_sha256']:r['version']=r['binary_sha256']
    write_csv(out/'variants.csv',inventory)
    validations=dict(application_sources_unchanged=True,tool_binaries_unchanged=True,input_hashes_unchanged=True,
                     parser_formatter_same_as_original=meta['original_parser_formatter_identical'])
    if a.verify_reuse:
        env=dict(os.environ,LC_ALL='C')
        def check_rows(label,history,binary,rows):
            hm=json.loads((history/'metadata.json').read_text())
            if sha(binary)!=hm['binary_sha256']:raise RuntimeError('Cannot reuse binary: '+label)
            inputs={r['workload']:r for r in hm['inputs']}
            results=[]
            with tempfile.TemporaryDirectory(prefix='fmt-reuse-') as tmp:
                tmp=pathlib.Path(tmp);refs={}
                for row in rows:
                    work=row['workload'];input=out/manifest['aux_'+work]['path']
                    assert inputs[work]['sha256']==manifest['aux_'+work]['sha256']
                    if work not in refs:
                        ref=tmp/(work+'.gnu')
                        cmd=[gnu,'-w','80',str(input)]
                        with ref.open('wb') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.PIPE,env=env,timeout=300)
                        if r.returncode:raise RuntimeError('GNU reuse reference failed')
                        refs[work]=(ref,sha(ref))
                    cmd=[str(binary),'-j',row['workers'],'-w','80','--batch',row['mode'],'--batch-size',row['batch_size'],
                         '--target-bytes',row['target_bytes'],'--queue-size',row['queue']]
                    if label=='static':cmd+=['--scheduler',row['scheduler']]
                    cmd.append(str(input));actual=tmp/'actual'
                    with actual.open('wb') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.PIPE,env=env,timeout=300)
                    cmp=subprocess.run(['cmp',str(refs[work][0]),str(actual)],capture_output=True,timeout=300)
                    tags={k:row[k] for k in ('workload','scheduler','mode','workers','batch_size','target_bytes','queue')}
                    valid=not r.returncode and not cmp.returncode and sha(actual)==refs[work][1]
                    result=dict(**tags,binary_sha256=sha(binary),input_sha256=inputs[work]['sha256'],gnu_exit=0,
                                variant_exit=r.returncode,cmp_exit=cmp.returncode,sha256=sha(actual),gnu_sha256=refs[work][1],
                                status='MATCH' if valid else 'INVALID',source=str(history/'summary.csv'))
                    results.append(result)
                    with (out/'commands.log').open('a') as f:f.write(json.dumps(dict(event='reuse_correctness',argv=cmd,exit_code=r.returncode,cmp_exit=cmp.returncode))+'\n')
                    if not valid:(out/'logs'/(label+'_reuse_diff.log')).write_bytes(r.stderr+cmp.stdout+cmp.stderr)
            write_csv(out/('reused_'+label+'_correctness.csv'),results)
            return dict(source=str(history),binary_sha256=sha(binary),verified=len(results),valid=sum(r['status']=='MATCH' for r in results),
                        note='Historical timings retained; new GNU checks only, file input, no merged new timed samples.')
        history=BASE/'static_comparison'
        rows=[r for r in read_csv(history/'summary.csv') if r['workers'] in ('4','8')]
        validations['static']=check_rows('static',history,latest,rows)
        history=BASE/'ablation_selected'
        validations['tuned']=check_rows('tuned',history,BASE/'checkpoints/ablation/parallel_fmt',read_csv(history/'summary.csv'))
    if a.measure_overhead:
        settings=meta['settings']
        args=argtypes.Namespace(**{k:v for k,v in settings.items() if k!='version'},output=out,resume=True,prepare_only=False)
        campaign=Campaign(args);campaign.inputs_meta=manifest
        existing=read_csv(out/'overhead.csv')
        done={(r['config_hash'],int(r['detail']),int(r['repeat'])) for r in existing}
        profiles=[campaign.config('overhead','aux_'+w,v,4,32) for w in ('short','uniform','mixed','skewed') for v in ('S','F','A')]
        rng=random.Random(8801)
        with tempfile.TemporaryDirectory(prefix='fmt-overhead-') as tmp,open(os.devnull,'wb') as sink:
            for cfg in profiles:
                if str(campaign.check(cfg)['valid'])!='True':raise RuntimeError('Invalid overhead input')
                actual=pathlib.Path(tmp)/'detail.out'
                with actual.open('wb') as f:r=campaign.invoke(cfg,f,extra=['--stats-detail'])
                _,expected=campaign.reference(cfg['workload'])
                if r['exit_code'] or sha(actual)!=expected:raise RuntimeError('Detail changes output')
                for detail in (0,1):campaign.invoke(cfg,sink,extra=['--stats-detail'] if detail else [])
            for repeat in range(5):
                order=[(cfg,detail) for cfg in profiles for detail in (0,1)];rng.shuffle(order)
                for cfg,detail in order:
                    if (cfg['config_hash'],detail,repeat) in done:continue
                    r=campaign.invoke(cfg,sink,extra=['--stats-detail'] if detail else [],timed=True)
                    row=dict(config_hash=cfg['config_hash'],workload=cfg['workload'],variant=cfg['variant'],workers=4,queue=32,
                             detail=detail,repeat=repeat,elapsed_s=r['elapsed_s'],exit_code=r['exit_code'],status='OK' if r['exit_code']==0 and not r['timeout'] else 'ERROR')
                    append_csv(out/'overhead.csv',row);existing.append(row)
        summary=[]
        for cfg in profiles:
            values={detail:[float(r['elapsed_s']) for r in existing if r['config_hash']==cfg['config_hash'] and int(r['detail'])==detail and r['status']=='OK'] for detail in (0,1)}
            off=statistics.median(values[0]);on=statistics.median(values[1])
            summary.append(dict(workload=cfg['workload'],variant=cfg['variant'],workers=4,queue=32,samples_off=len(values[0]),samples_on=len(values[1]),
                                off_median_s=off,on_median_s=on,on_over_off=on/off,overhead_percent=(on-off)/off*100,
                                off_q25_s=quantile(values[0],.25),off_q75_s=quantile(values[0],.75),on_q25_s=quantile(values[1],.25),on_q75_s=quantile(values[1],.75)))
        write_csv(out/'overhead_summary.csv',summary)
        (out/'overhead_plan.json').write_text(json.dumps(dict(binary_sha256=meta['binary_hashes']['build/latest/parallel_fmt'],repeats=5,profiles=profiles,
            scope='stdin regular file, stdout /dev/null; separate overhead experiment; never used for speedup rankings'),indent=2)+'\n')
        validations['overhead_samples']=len(existing)
    (out/'provenance_validation.json').write_text(json.dumps(validations,indent=2)+'\n')
    print(json.dumps(validations,indent=2))


if __name__=='__main__':main()
