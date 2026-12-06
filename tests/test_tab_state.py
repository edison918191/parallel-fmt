#!/usr/bin/env python3
"""Exact-byte cross-task state regression, including delayed lookahead."""
import argparse
import csv
import os
import pathlib
import random
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = dict(os.environ, LC_ALL='C')


def fixtures():
    text = b'alpha beta gamma delta epsilon zeta theta kappa lambda '
    yield 'earlier_tab', b'word\tone two\n\n        '+text+b'\n'
    yield 'leading_tab', b'\t'+text+b'\n\n        '+text+b'\n'
    yield 'interior_tab', b'word\tone two\n\n        '+text+b'\n'
    yield 'tab_blank', b'        '+text+b'\n\t\n        '+text+b'\n'
    yield 'lookahead', b'        first paragraph\n\t\tnext paragraph\n'
    yield 'lookahead_not_body', b'        first paragraph\n  next\tparagraph\n'
    yield 'lookahead_after_blank', b'        first paragraph\n\n\t\tnext paragraph\n'
    yield 'lookahead_long_flush', b'        '+text*3000+b'\n\t\tnext paragraph\n'
    yield 'no_tabs', text+b'\n\n        '+text+b'\n'
    yield 'eof', b'a\tb\n\n        '+text
    yield 'mixed_indent', b'  '+text+b'\n\t'+text+b'\n        '+text+b'\n'
    for place in range(3):
        yield 'tab_position_'+str(place), b'\n\n'.join((b'\t' if i == place else b'        ')+text for i in range(3))+b'\n'
    yield 'worker_reuse', (b'word\tone\n\n        '+text+b'\n\n')*50
    rng = random.Random(741)
    for i in range(120):
        data = b'\n'.join(rng.choice([b'',b' ',b'\t',b'\t\t',b'        ',b' \t'])+
                          rng.choice([b'',text*rng.randrange(1,8)]) for _ in range(rng.randrange(2,20)))
        yield 'random_%03d'%i, data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary',type=pathlib.Path,default=ROOT/'parallel_fmt')
    p.add_argument('--before',type=pathlib.Path)
    p.add_argument('--csv',type=pathlib.Path)
    p.add_argument('--quick',action='store_true')
    p.add_argument('--pipeline',choices=['eager','stream'])
    a=p.parse_args();rows=[];failures=[]
    for index,(name,data) in enumerate(fixtures()):
        for width in (40,80,120):
            g=subprocess.check_output(['fmt','-w',str(width)],input=data,env=ENV)
            # Full policy/scheduler/worker matrix on deterministic edge cases;
            # seeded random cases rotate a representative configuration.
            configs=[(s,m,w) for s in ('dynamic','static') for m in ('single','fixed','size','queue','adaptive')
                     for w in (1,2,4,8,16)] if index < 15 and not a.quick else [
                         (('dynamic','static')[index%2],('single','fixed','size','queue','adaptive')[index%5],(1,2,4,8,16)[index%5])]
            for s,m,w in configs:
                cmd=[str(a.binary.resolve()),'-w',str(width),'-j',str(w),'--scheduler',s,'--batch',m,'--queue-size','3','--batch-size','4']
                if a.pipeline:cmd+=['--pipeline',a.pipeline]
                result=subprocess.run(cmd,input=data,capture_output=True,env=ENV,timeout=20)
                actual=result.stdout;status='MATCH' if result.returncode==0 and actual==g else 'INVALID'
                first=next((i for i,(x,y) in enumerate(zip(actual,g)) if x!=y),min(len(actual),len(g))) if actual!=g else ''
                rows.append(dict(phase='after',fixture=name,width=width,scheduler=s,policy=m,workers=w,status=status,first_byte=first))
                if status!='MATCH':failures.append((name,width,s,m,w,repr(data),repr(actual),repr(g)))
            if a.before:
                actual=subprocess.check_output([str(a.before.resolve()),'-w',str(width)],input=data,env=ENV)
                rows.append(dict(phase='before',fixture=name,width=width,scheduler='dynamic',policy='single',workers=4,
                                 status='MATCH' if actual==g else 'INVALID',first_byte=next((i for i,(x,y) in enumerate(zip(actual,g)) if x!=y),min(len(actual),len(g))) if actual!=g else ''))
    if a.csv:
        a.csv.parent.mkdir(parents=True,exist_ok=True)
        with a.csv.open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    for phase in ('before','after'):
        subset=[r for r in rows if r['phase']==phase]
        if subset:print(phase,len(subset),'checks;',sum(r['status']=='MATCH' for r in subset),'MATCH;',sum(r['status']!='MATCH' for r in subset),'INVALID')
    if failures:
        print('FIRST FAILURE:',failures[0]);raise SystemExit(1)

if __name__=='__main__':main()
