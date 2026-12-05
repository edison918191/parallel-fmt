#!/usr/bin/env python3
"""Byte comparisons, bounded-queue stress, CLI and failure regressions."""
import argparse
import os
import pathlib
import random
import subprocess
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--binary', default=str(ROOT / 'parallel_fmt'))
    ap.add_argument('--baseline')
    args = ap.parse_args()
    binary = args.binary
    checks = 0
    def run(data, options=(), path=None):
        cmd = [binary, *options]
        if path is not None:
            cmd.append(str(path))
        return subprocess.run(cmd, input=data if path is None else None,
                              capture_output=True, check=True, timeout=30).stdout
    rng = random.Random(403)
    fixtures = [b'', b'\n\n \n', b'alpha beta gamma', b'word ' * 60000 + b'\n',
                b'\n'.join((b'one two three', b'  indent here', b'\tTabbed line')),
                b'\n\n'.join(('task %d ' % i).encode() + b'word ' * rng.choice([1, 5, 100, 2000])
                              for i in range(301)) + b'\n']
    fixtures += [p.read_bytes() for p in sorted((ROOT / 'tests').glob('*.txt'))]
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / 'input'
        for data in fixtures:
            path.write_bytes(data)
            for width in (40, 80, 120):
                reference = run(data, ['-w', str(width)])
                if args.baseline:
                    old = subprocess.check_output([args.baseline, '-w', str(width), str(path)], timeout=30)
                    if old != reference:
                        gnu = subprocess.check_output(['fmt', '-w', str(width), str(path)], timeout=30)
                        assert reference == gnu, 'difference from historical baseline is not a GNU correctness fix'
                    checks += 1
                for j in (1, 2, 4, 8):
                    for mode in ('single', 'fixed', 'adaptive'):
                        # Rotate independent caps to cover the representative matrix.
                        for q, k, budget in ((1, 1, 1), (3, 4, 256), (16, 32, 16384), (3, 64, 65536)):
                            options = ['-w', str(width), '-j', str(j), '--batch', mode,
                                       '--queue-size', str(q), '--batch-size', str(k),
                                       '--target-bytes', str(budget)]
                            assert run(data, options, path) == reference, options
                            checks += 1
                for mode in ('fixed', 'adaptive'):
                    assert run(data, ['-w', str(width), '--batch', mode]) == reference
                    checks += 1
        # Thousands of wraps, deliberately expensive tasks interleaved with tiny ones.
        data = b'\n\n'.join(('id%d ' % i).encode() + b'word ' * (2000 if i % 101 == 0 else 2)
                            for i in range(6000))
        for mode in ('single', 'fixed', 'adaptive'):
            assert run(data, ['-j', '8', '--queue-size', '3', '--batch', mode]) == run(data)
            checks += 1
        # Slow consumer, timeout, and exact output comparison.
        expected = run(data)
        path.write_bytes(data)
        proc = subprocess.Popen([binary, '--batch', 'adaptive', '--queue-size', '1', str(path)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        chunks = []
        def consume():
            while True:
                chunk = proc.stdout.read(257)
                if not chunk:
                    break
                chunks.append(chunk)
                time.sleep(0.0001)
        thread = threading.Thread(target=consume, daemon=True)
        thread.start()
        assert proc.wait(timeout=30) == 0
        thread.join(timeout=5)
        assert not thread.is_alive() and b''.join(chunks) == expected
        checks += 1
        if '--scheduler' in subprocess.check_output([binary, '--help'], text=True):
            proc = subprocess.Popen([binary, '--scheduler', 'static', '-j', '16', '--batch', 'fixed',
                                     '--queue-size', '1', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            chunks = []
            thread = threading.Thread(target=consume, daemon=True)
            thread.start()
            assert proc.wait(timeout=30) == 0
            thread.join(timeout=5)
            assert not thread.is_alive() and b''.join(chunks) == expected
            checks += 1
        # Buffered write failure and broken pipe must exit, never deadlock.
        with open('/dev/full', 'wb') as out:
            p = subprocess.run([binary, str(path)], stdout=out, stderr=subprocess.PIPE, timeout=30)
            assert p.returncode != 0 and p.stderr
            checks += 1
        p = subprocess.Popen([binary, str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdout.close()
        assert p.wait(timeout=30) != 0 and p.stderr.read()
        checks += 1
        p = subprocess.run([binary, str(path.parent)], capture_output=True, timeout=30)
        assert p.returncode != 0 and p.stderr
        checks += 1
    for option in ('--queue-size', '--batch-size', '--target-bytes', '-j'):
        for value in ('0', '-1', 'abc', '18446744073709551616', '1x'):
            p = subprocess.run([binary, option, value], input=b'', capture_output=True, timeout=5)
            assert p.returncode != 0 and p.stderr
            checks += 1
    for options in (['--batch', 'unknown'], ['--queue-size', '18446744073709551615'],
                    ['-w', '-1'], ['-w', '2501'], ['--batch-size']):
        p = subprocess.run([binary, *options], input=b'', capture_output=True, timeout=5)
        assert p.returncode != 0 and p.stderr
        checks += 1
    # Diagnostics prove that batching is exercised in the integration path.
    data = b'hello world\n\n' * 101
    for mode in ('fixed', 'adaptive'):
        p = subprocess.run([binary, '--batch', mode, '--batch-size', '32', '--stats'],
                           input=data, capture_output=True, check=True, timeout=30)
        stats = dict(x.split('=') for x in p.stderr.decode().split())
        assert int(stats['tasks']) == 101 and int(stats['batches']) < 101
        assert 1 < int(stats['max_batch']) <= 32
        checks += 1
    from test_phase2 import checks as phase2_checks
    checks += phase2_checks(binary, args.baseline)
    print('batching:', checks, 'PASS, 0 FAIL')

if __name__ == '__main__':
    main()
