#!/usr/bin/env python3
"""Validate final measured artifacts; no new performance experiment is run."""
import argparse
import csv
import hashlib
import json
import pathlib
import re
import subprocess

from run_final_eval import ROOT, read_csv, sha


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',type=pathlib.Path);a=p.parse_args()
    out=a.directory.resolve();meta=json.loads((out/'metadata.json').read_text());inputs=json.loads((out/'input_manifest.json').read_text())
    for path,value in meta['binary_hashes'].items():assert sha(out/path)==value,path
    for path,value in meta['source_hashes'].items():assert sha(ROOT/path)==value,path
    assert subprocess.check_output(['git','-C',ROOT,'diff','--binary'])==(out/'working_tree.diff').read_bytes(),'Pre-existing tracked changes were altered'
    rows=read_csv(out/'raw.csv');correct=read_csv(out/'correctness.csv');summary=read_csv(out/'summary.csv')
    valid={r['config_hash'] for r in correct if r['status']=='MATCH'}
    assert all(r['status']=='OK' and r['config_hash'] in valid for r in rows)
    assert all(r['config_hash'] in valid and int(r['samples'])==meta['settings']['repeats'] for r in summary)
    assert len({(r['config_hash'],r['repeat']) for r in rows})==len(rows),'Duplicate timed sample'
    probes=[json.loads(line) for line in (out/'diagnostics.jsonl').read_text().splitlines()]
    for r in probes:
        m=r['metrics'];ws=m['workers']
        assert m['spool_ns']==0
        assert m['submitted']==m['claimed']==m['written']==sum(w['batches'] for w in ws)
        assert m['tasks']==sum(w['tasks'] for w in ws)
        assert sum(w['bytes'] for w in ws)==inputs[r['workload']]['bytes']
        assert m['peak_outstanding_batches']<=r['queue']
        assert m['hol_wait_ns']<=m['writer_wait_ns']<=m['elapsed_ns']
        assert all(w['claim_wait_ns']==w['startup_parse_wait_ns']+w['dispatch_wait_ns']+w['drain_wait_ns'] for w in ws)
    signatures=read_csv(out/'boundary_signatures.csv')
    for r in signatures:
        path=out/'boundary_logs'/(r['config_hash']+'.csv');assert sha(path)==r['boundary_sha256']
        records=[list(map(int,line.split(','))) for line in path.read_text().splitlines()]
        assert records[0][1]==0 and records[0][4]==0
        for i,b in enumerate(records):
            assert b[0]==i and b[2]-b[1]+1==b[3] and b[5]-b[4]==b[6]
            if i:assert b[1]==records[i-1][2]+1 and b[4]==records[i-1][5]
        assert records[-1][5]==inputs[r['workload']]['bytes']
        assert sum(b[3] for b in records)==inputs[r['workload']]['parser_tasks']
    for file,count in [('reused_static_correctness.csv',32),('reused_tuned_correctness.csv',60),('boundary_probe_correctness.csv',16)]:
        rs=read_csv(out/file);assert len(rs)==count and all(r['status']=='MATCH' for r in rs),file
    overhead=read_csv(out/'overhead.csv');assert len(overhead)==120 and all(r['status']=='OK' for r in overhead)
    assert json.loads((out/'resume_validation.json').read_text())['no_new_commands']
    from PIL import Image
    figures=json.loads((out/'plots/figures.json').read_text())
    for figure in figures:
        for ext in ('png','pdf','svg'):
            path=out/'plots'/(figure['figure']+'.'+ext);assert path.stat().st_size>1000
            if ext=='png':
                with Image.open(path) as img:assert min(img.info['dpi'])>=200
    for name in ('FINAL_EVALUATION_REPORT.md','PRESENTATION_EVIDENCE.md'):
        for link in re.findall(r'\]\(([^)]+)\)',(ROOT/name).read_text()):
            if '://' not in link:assert (ROOT/link).exists(),link
    result=dict(valid_timed_samples=len(rows),valid_summary_conditions=len(summary),diagnostic_probes=len(probes),
                correctness={status:sum(r['status']==status for r in correct) for status in ('MATCH','INVALID','BLOCKED')},
                boundary_signatures=len(signatures),boundary_probe_gnu_checks=16,reused_static_gnu_checks=32,reused_tuned_gnu_checks=60,
                overhead_samples=len(overhead),all_regular_stdin_spool_ns_zero=True,application_sources_unchanged=True,
                preexisting_tracked_diff_unchanged=True,all_invalid_excluded=True,exported_figures=len(figures),formats=['png >=200dpi','SVG','PDF'],
                duplicate_samples=False,report_links_valid=True)
    (out/'validation.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
