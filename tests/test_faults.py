#!/usr/bin/env python3
import json
import os
import pathlib
import re
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory(prefix='fmt-faults-') as tmp:
        binary = pathlib.Path(tmp) / 'faults'
        cmd = ['gcc', '-std=c11', '-D_POSIX_C_SOURCE=200809L', '-g', '-O1', '-pthread', '-I.',
               '-Wall', '-Wextra', '-Wpedantic', '-fsanitize=address,undefined',
               '-fno-omit-frame-pointer', '-no-pie',
               'parallel_fmt.c', 'scheduler.c', 'writer.c', 'metrics.c', 'parser.c', 'formatter.c',
               'tests/fault_injection.c', '-o', str(binary)]
        for symbol in ('malloc', 'calloc', 'realloc', 'pthread_create', 'pthread_mutex_init',
                       'pthread_cond_init', 'format_task', 'format_task_into', 'fread', 'fwrite', 'clock_gettime'):
            cmd.append('-Wl,--wrap=' + symbol)
        subprocess.run(cmd, cwd=ROOT, check=True)
        path = pathlib.Path(tmp) / 'input'
        path.write_bytes(b'alpha beta gamma delta\n\n' * 200)
        read_path = pathlib.Path(tmp) / "read_input"
        read_path.write_bytes((b"x" * 16384 + b"\n\n") * 200)
        count = 0
        help_text = subprocess.check_output([str(binary), '--help'], text=True)
        schedulers = ['dynamic', 'static'] if '--scheduler' in help_text else ['dynamic']
        for pipeline in ('stream', 'eager'):
            for scheduler in schedulers:
                for detail in (False, True):
                    extra = ['--pipeline', pipeline] + (['--scheduler', scheduler] if '--scheduler' in help_text else []) + (['--stats-detail'] if detail else [])
                    probe = subprocess.run([str(binary), '-j', '4', '--queue-size', '3', '--batch', 'fixed', '--batch-size', '4', *extra, str(path)],
                                           env=dict(os.environ, COUNT_ALLOC='1'), capture_output=True, timeout=10)
                    assert probe.returncode == 0, probe.stderr
                    allocs = int(re.search(rb'allocations=(\d+)', probe.stderr).group(1))
                    for variable, attempts in [('FAIL_ALLOC', range(1, allocs + 1)), ('FAIL_THREAD', (1, 3)),
                                               ('FAIL_MUTEX', (1,)), ('FAIL_COND', range(1, 7 if scheduler == 'static' else 3)),
                                               ('FAIL_FORMAT', (1, 3, 35)), ('FAIL_READ', (1, 3, 35)),
                                               ('FAIL_WRITE', (1, 3, 35))]:
                        for n in attempts:
                            p = subprocess.run([str(binary), '-j', '4', '--queue-size', '3', '--batch', 'fixed', '--batch-size', '4', *extra, str(read_path if variable == 'FAIL_READ' else path)],
                                               env=dict(os.environ, **{variable: str(n)}), capture_output=True, timeout=10)
                            assert p.returncode == 1 and b'parallel_fmt:' in p.stderr, (variable, n, p.stderr)
                            assert b'Sanitizer' not in p.stderr and b'runtime error:' not in p.stderr, (variable, n, p.stderr)
                            count += 1
                extra = ['--pipeline', pipeline] + (['--scheduler', scheduler] if '--scheduler' in help_text else [])
                p = subprocess.run([str(binary), *extra, str(path)], env=dict(os.environ, FORBID_CLOCK='1'),
                                   capture_output=True, timeout=10)
                assert p.returncode == 0 and not p.stderr, p.stderr
                count += 1
                p = subprocess.run([str(binary), *extra, '-j', '4', '--queue-size', '3', '--batch', 'fixed',
                                    '--batch-size', '4', '--stats-detail', str(path)],
                                   env=dict(os.environ, SLOW_TASK0='1'), capture_output=True, timeout=10)
                assert p.returncode == 0, p.stderr
                m = json.loads(p.stderr)
                assert m['hol_events'] > 0 and m['hol_wait_ns'] > 0
                count += 1
        print('fault injection (ASan/UBSan):', count, 'PASS, 0 FAIL')

if __name__ == '__main__':
    main()
