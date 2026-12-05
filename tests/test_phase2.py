#!/usr/bin/env python3
"""Additional gates selected by the capabilities present in --help."""
import json
import subprocess


def checks(binary, baseline=None):
    def run(options, data):
        return subprocess.run([binary,*options],input=data,capture_output=True,check=True,timeout=30)
    help_text=run(['--help'],b'').stdout.decode()
    assert '--stats-detail' in help_text and '--scheduler' in help_text and '|size|' in help_text, 'missing Phase 2 CLI capabilities'
    modes=['single','fixed','adaptive']
    if '|size|' in help_text:
        modes+=['size','queue']
    schedulers=['dynamic','static'] if '--scheduler' in help_text else ['dynamic']
    count=0
    data=b'\tfirst '+b'word '*18000+b'\n\n'+b'\n\n'.join(('id%d ' % i).encode()+b'word '*(1 if i%29 else 3000) for i in range(211))+b'\x00tail'
    for width in (40,80,120):
        reference=run(['-w',str(width)],data).stdout
        if baseline:
            assert reference==subprocess.check_output([baseline,'-w',str(width)],input=data,timeout=30)
            count+=1
        for scheduler in schedulers:
            for mode in modes:
                for workers in (1,2,4,8,16):
                    for queue in (1,2,3):
                        options=['-w',str(width),'-j',str(workers),'--queue-size',str(queue),
                                 '--batch',mode,'--batch-size','4','--target-bytes','256']
                        if '--scheduler' in help_text: options+=['--scheduler',scheduler]
                        actual=run(options,data)
                        assert actual.stdout==reference,(scheduler,mode,workers,queue,width)
                        count+=1
                        if width==80 and workers==4:
                            detailed=run([*options,'--stats-detail','--stats'],data)
                            assert detailed.stdout==reference
                            legacy,line=detailed.stderr.decode().splitlines()
                            assert set(x.split('=')[0] for x in legacy.split())=={'tasks','batches','avg_batch','max_batch','queue_full'}
                            m=json.loads(line); ws=m['workers']
                            assert m['submitted']==m['claimed']==m['written']==sum(w['batches'] for w in ws)
                            assert m['tasks']==sum(w['tasks'] for w in ws)
                            assert len(data)==sum(w['bytes'] for w in ws)
                            assert sum(m['batch_task_hist'])==sum(m['batch_byte_log2_hist'])==m['submitted']
                            assert m['peak_outstanding_batches']<=queue
                            cap=1 if mode=='single' else 8 if mode=='queue' else 4
                            assert m['peak_outstanding_tasks']<=queue*cap
                            assert m['peak_outstanding_input_bytes']<=len(data)
                            assert sum(m['budget_tier_counts'])==(m['submitted'] if mode in ('queue','adaptive') else 0)
                            assert 0<=m['hol_wait_ns']<=m['writer_wait_ns']<=m['elapsed_ns']
                            assert m['elapsed_ns']>0 and m['parse_ns']>0
                            for w in ws:
                                assert w['claim_wait_ns']==w['startup_parse_wait_ns']+w['dispatch_wait_ns']+w['drain_wait_ns']
                                assert 0<=w['idle_ratio']<=1 and 0<=w['dispatch_idle_ratio']<=1
                            if scheduler=='static':
                                assert [w['batches'] for w in ws]==[m['submitted']//4+(i<m['submitted']%4) for i in range(4)]
                            count+=1
    for scheduler in schedulers:
        for mode in modes:
            options=['--batch',mode,'-j','16','--queue-size','1','--stats-detail']
            if '--scheduler' in help_text: options+=['--scheduler',scheduler]
            for data in (b'',b'one paragraph without newline',b'\n\n'):
                actual=run(options,data)
                assert actual.stdout==run([],data).stdout
                m=json.loads(actual.stderr)
                assert m['submitted']==m['claimed']==m['written']
                count+=1
    if 'queue' in modes:
        p=subprocess.run([binary,'--batch','queue','--batch-size','18446744073709551615'],input=b'',capture_output=True,timeout=5)
        assert p.returncode and p.stderr
        count+=1
    if '--scheduler' in help_text:
        p=subprocess.run([binary,'--scheduler','bogus'],input=b'',capture_output=True,timeout=5)
        assert p.returncode and p.stderr
        count+=1
    print('phase2:',count,'PASS, 0 FAIL')
    return count


if __name__=='__main__':
    import argparse
    import pathlib
    parser=argparse.ArgumentParser()
    parser.add_argument('--binary',default=str(pathlib.Path(__file__).resolve().parents[1]/'parallel_fmt'))
    parser.add_argument('--baseline')
    args=parser.parse_args()
    checks(args.binary,args.baseline)
