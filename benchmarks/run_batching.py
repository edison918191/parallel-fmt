#!/usr/bin/env python3
"""Reproducible local smoke benchmark, independent from correctness tests."""
import argparse
import csv
import datetime
import hashlib
import json
import os
import pathlib
import platform
import random
import statistics
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]

def generate(path, kind, size, seed=42):
    rng = random.Random(seed)
    written = 0
    with path.open('wb') as f:
        while written < size:
            words = {'short': 8, 'uniform': 256, 'mixed': rng.choice([8, 64, 512, 2048]),
                     'skewed': 8192 if rng.random() < .02 else 8}[kind]
            block = (' '.join(rng.choices('parallel systems workers scheduler memory output'.split(), k=words))
                     + '\n\n').encode()
            f.write(block)
            written += len(block)
    return written

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--baseline', required=True)
    ap.add_argument('--binary', default=str(ROOT / 'parallel_fmt'))
    ap.add_argument('--size-mib', type=int, default=2)
    ap.add_argument('--repeats', type=int, default=5)
    ap.add_argument('--focus', action='store_true', help='confirm GNU/original/single/fixed32/adaptive16K; 4 workers, queue 8')
    ap.add_argument('--output', default=str(ROOT / 'benchmarks' / 'results'))
    a = ap.parse_args()
    if a.size_mib < 1 or a.repeats < 5:
        ap.error('positive MiB and at least five samples required')
    out = pathlib.Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    metadata = dict(date=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(), platform=platform.platform(), cpu=platform.processor(),
                    logical_cpus=os.cpu_count(), compiler=subprocess.check_output(['gcc', '--version'], text=True).splitlines()[0],
                    flags='-std=c11 -D_POSIX_C_SOURCE=200809L -O2 -Wall -Wextra -Wpedantic -pthread',
                    baseline_commit='8a63ea591ac83d8a110c6e19f36e661370fd2ae5',
                    focus=a.focus, width=80, size_mib=a.size_mib, repeats=a.repeats, seed=42,
                    baseline_sha256=hashlib.sha256(pathlib.Path(a.baseline).read_bytes()).hexdigest(),
                    binary_sha256=hashlib.sha256(pathlib.Path(a.binary).read_bytes()).hexdigest())
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    fields = ['workload', 'bytes', 'config', 'workers', 'queue', 'repeat', 'elapsed_s', 'user_s', 'sys_s',
              'peak_rss_kib', 'throughput_mib_s', 'tasks', 'batches', 'avg_batch', 'max_batch', 'queue_full']
    rows = []
    with tempfile.TemporaryDirectory(prefix='fmt-bench-') as tmp, (out / 'raw.csv').open('w') as raw:
        writer = csv.DictWriter(raw, fieldnames=fields)
        writer.writeheader()
        timefile = pathlib.Path(tmp) / 'time'
        for kind in ('short', 'uniform', 'mixed', 'skewed'):
            path = pathlib.Path(tmp) / (kind + '.txt')
            size = generate(path, kind, a.size_mib * 1024**2)
            configs = [('gnu', 1, 0, ['fmt', '-w', '80'])]
            for j in (1, 2, 4, 8):
                configs += [('original', j, 2*j, [a.baseline, '-j', str(j), '-w', '80'])]
                # Compare all new policies at the same capacity, separately sweep capacity below.
                policies = [('single', ['--batch', 'single'])]
                policies += [('fixed%d' % k, ['--batch', 'fixed', '--batch-size', str(k)]) for k in (4,16,32,64)]
                policies += [('adaptive%dK' % k, ['--batch', 'adaptive', '--target-bytes', str(k*1024)])
                             for k in (4,16,64)]
                configs += [(name, j, 16, [a.binary, '-j', str(j), '-w', '80', '--queue-size', '16', *opts])
                            for name, opts in policies]
            for q in (1,3,8,32):
                for mode in ('single', 'fixed', 'adaptive'):
                    configs.append((mode + '_queue_sweep', 4, q,
                                    [a.binary, '-j', '4', '-w', '80', '--queue-size', str(q), '--batch', mode]))
            if a.focus:
                configs = [c for c in configs if c[0] == 'gnu' or
                           (c[0] == 'original' and c[1] == 1) or
                           (c[1] == 4 and c[0] in ('original', 'single', 'fixed32', 'adaptive16K'))]
                matched = []
                for name, j, q, cmd in configs:
                    if name in ('single', 'fixed32', 'adaptive16K'):
                        cmd = list(cmd)
                        cmd[cmd.index('--queue-size') + 1] = '8'
                        q = 8
                    matched.append((name, j, q, cmd))
                configs = matched
            reference = subprocess.check_output([a.baseline, '-w', '80', str(path)])
            # Correctness separately from timed runs; compare every configuration once.
            for name, j, q, cmd in configs:
                assert subprocess.check_output([*cmd, str(path)]) == reference, (kind, name, j, q)
            rng = random.Random(42)
            rng.shuffle(configs)
            with open(os.devnull, 'wb') as devnull:
                for name, j, q, cmd in configs:
                    stats = {}
                    if name not in ('gnu', 'original'):
                        probe = subprocess.run([*cmd, '--stats', str(path)], stdout=devnull,
                                               stderr=subprocess.PIPE, check=True, text=True)
                        stats = dict(x.split('=') for x in probe.stderr.split())
                    subprocess.run([*cmd, str(path)], stdout=devnull, check=True)  # warm-up
                    for repeat in range(a.repeats):
                        start = time.perf_counter()
                        subprocess.run(['/usr/bin/time', '-f', '%U,%S,%M', '-o', str(timefile),
                                        *cmd, str(path)], stdout=devnull, check=True)
                        elapsed = time.perf_counter() - start
                        user, system, rss = timefile.read_text().strip().split(',')
                        row = dict(workload=kind, bytes=size, config=name, workers=j, queue=q, repeat=repeat,
                                   elapsed_s=elapsed, user_s=user, sys_s=system, peak_rss_kib=rss,
                                   throughput_mib_s=size / 1024**2 / elapsed, **stats)
                        writer.writerow(row)
                        rows.append(row)
                        raw.flush()
            print(kind, 'complete:', len(configs), 'configurations', flush=True)
    groups = {}
    for row in rows:
        key = (row['workload'], row['config'], row['workers'], row['queue'])
        groups.setdefault(key, []).append(row)
    summary = []
    for (kind, config, j, q), samples in groups.items():
        times = [float(x['elapsed_s']) for x in samples]
        original = groups[(kind, 'original', j, 2*j)]
        base = statistics.median(float(x['elapsed_s']) for x in original)
        median = statistics.median(times)
        summary.append(dict(workload=kind, config=config, workers=j, queue=q, samples=len(times),
                            median_elapsed_s=median, stdev_elapsed_s=statistics.stdev(times),
                            min_elapsed_s=min(times), max_elapsed_s=max(times),
                            median_throughput_mib_s=statistics.median(float(x['throughput_mib_s']) for x in samples),
                            median_peak_rss_kib=statistics.median(int(x['peak_rss_kib']) for x in samples),
                            speedup_vs_original_same_workers=base / median))
    with (out / 'summary.csv').open('w') as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    print('Wrote', len(rows), 'samples;', len(summary), 'configurations', flush=True)

if __name__ == '__main__':
    main()
