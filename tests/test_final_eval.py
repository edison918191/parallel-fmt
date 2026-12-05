#!/usr/bin/env python3
"""Safety properties of the research harness: failures, timeouts, and resume."""
import argparse
import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'benchmarks'))
from run_final_eval import Campaign, append_csv, read_csv


class HarnessSafety(unittest.TestCase):
    def make_campaign(self,path):
        c=Campaign.__new__(Campaign);c.out=path;c.meta={};c.correct={};c.raw=[];c.planned=[];c.diags=[];c.diag_done=set()
        (path/'logs').mkdir();return c

    def test_timeout_kills_process_group_and_records_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.make_campaign(pathlib.Path(tmp))
            code="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)']);time.sleep(5)"
            result=c.command([sys.executable,'-c',code],timeout=.15)
            self.assertTrue(result['timeout']);self.assertNotEqual(result['exit_code'],0)
            self.assertLess(result['elapsed_s'],2)
            self.assertIn('"event": "result"',(c.out/'commands.log').read_text())

    def test_invalid_and_failed_rows_cannot_enter_speedup_rankings(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.make_campaign(pathlib.Path(tmp))
            for h,variant,status,correct in [('g','G','OK','MATCH'),('bad','S','OK','INVALID'),('failed','F','ERROR','MATCH')]:
                row=dict(config_hash=h,experiment='overall',workload='test',variant=variant,workers=1,queue=0,
                         batch_size=0,target_bytes=0,block='',bytes=100,repeat=0,status=status,valid=True,exit_code=0,
                         elapsed_s=.1 if h=='g' else .000001,user_s=.01,sys_s=0,peak_rss_kib=100,throughput_mib_s=1,stderr_log='')
                append_csv(c.out/'raw.csv',row);c.correct[h]={'status':correct}
            c.summarize()
            rows=read_csv(c.out/'summary.csv')
            self.assertEqual([r['variant'] for r in rows],['G'])
            self.assertEqual(len(read_csv(c.out/'raw.csv')),3)

    def test_resume_does_not_repeat_successful_measurements(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.make_campaign(pathlib.Path(tmp))
            c.correct={'complete':dict(valid='True',status='MATCH')}
            c.raw=[dict(config_hash='complete',repeat=i,status='OK') for i in range(2)]
            c.invoke=lambda *args,**kwargs: (_ for _ in ()).throw(AssertionError('completed run repeated'))
            cfg=dict(config_hash='complete',experiment='overall',workload='test')
            with contextlib.redirect_stdout(io.StringIO()):c.measure([cfg],2)
            self.assertEqual(len(c.raw),2)


if __name__=='__main__':unittest.main()
