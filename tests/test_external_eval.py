#!/usr/bin/env python3
"""Harness invariants for real GP argv, job intervals and held-out tuning."""
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'benchmarks'))
from run_external_eval import concurrency, tune_choice, External

class Harness(unittest.TestCase):
    def test_concurrency_uses_intervals_not_job_count(self):
        rows=[dict(Starttime='1',JobRuntime='1'),dict(Starttime='1.5',JobRuntime='1'),dict(Starttime='3',JobRuntime='1')]
        self.assertEqual(concurrency(rows),2)
        self.assertEqual(concurrency([dict(Starttime='1',JobRuntime='1'),dict(Starttime='2',JobRuntime='1')]),1)
    def test_incomplete_fast_candidate_cannot_win(self):
        rows=[dict(workload=k,workers=4,block=b,median_s=t,complete=ok) for k,b,t,ok in [
            ('a','1M',1,True),('b','1M',2,True),('a','64K',.01,True),('b','64K',0,False)]]
        self.assertEqual(tune_choice(rows,['1M','64K'])['selected'],'1M')
    def test_gp_modes_use_real_tool_and_literal_separator(self):
        c=External.__new__(External);c.out=pathlib.Path('/tmp/path with spaces');c.inputs={'x':{'path':'input.txt'}}
        c.parallel='/usr/bin/parallel';c.gnu='/tmp/gnu fmt'
        for mode in ('pipe','pipepart'):
            cmd=c.argv(dict(workload='x',variant='GP-'+mode+'-default',workers=4,block='1M'))
            self.assertEqual(cmd[0],c.parallel);self.assertIn('--'+mode,cmd)
            self.assertEqual(cmd[cmd.index('--recend')+1],'\n\n')
            self.assertEqual('-a' in cmd,mode=='pipepart')
            self.assertEqual(cmd[-1],"'/tmp/gnu fmt' -w 80")

if __name__=='__main__':unittest.main()
