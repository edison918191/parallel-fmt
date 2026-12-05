#!/usr/bin/env python3
"""Compare the original code and batching policies over 1..16 workers."""
import argparse
import csv
import datetime
import hashlib
import json
import os
import pathlib
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from run_batching import generate

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASELINE_COMMIT = '8a63ea591ac83d8a110c6e19f36e661370fd2ae5'
ENV = dict(os.environ, LC_ALL='C')


def positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError('must be positive')
    return value


def digest(path):
    result = hashlib.sha256()
    with pathlib.Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def original_binary(args, out):
    if args.baseline:
        return pathlib.Path(args.baseline).resolve(), {'source': 'user-supplied binary'}
    source = out / 'baseline_source'
    source.mkdir()
    commit = subprocess.check_output(['git', 'rev-parse', args.baseline_commit + '^{commit}'],
                                     cwd=ROOT, text=True).strip()
    for name in ('parallel_fmt.c', 'parser.c', 'parser.h', 'formatter.c', 'formatter.h'):
        data = subprocess.check_output(['git', 'show', commit + ':' + name], cwd=ROOT)
        (source / name).write_bytes(data)
    binary = out / 'original_fmt'
    cmd = ['gcc', '-std=c11', '-D_POSIX_C_SOURCE=200809L', '-O2', '-Wall', '-Wextra',
           '-Wpedantic', '-pthread', 'parallel_fmt.c', 'parser.c', 'formatter.c', '-o', str(binary)]
    subprocess.run(cmd, cwd=source, env=ENV, check=True)
    return binary, {'commit': commit, 'build_command': cmd}


def configurations(binary, baseline, workers, args):
    configs = [('gnu', 1, 0, ['fmt', '-w', str(args.width)])] if not args.no_gnu else []
    for j in workers:
        configs.append(('original', j, 2 * j, [str(baseline), '-j', str(j), '-w', str(args.width)]))
        queue = args.queue_size or 2 * j
        for mode in ('single', 'fixed', 'adaptive'):
            cmd = [str(binary), '-j', str(j), '-w', str(args.width), '--queue-size', str(queue),
                   '--batch', mode, '--batch-size', str(args.batch_size),
                   '--target-bytes', str(args.target_bytes)]
            configs.append((mode, j, queue, cmd))
    return configs


def summarize(rows, out):
    groups = {}
    for row in rows:
        groups.setdefault((row['workload'], row['config'], row['workers'], row['queue']), []).append(row)
    medians = {key: statistics.median(r['elapsed_s'] for r in values) for key, values in groups.items()}
    summary = []
    def reference(workload, config, workers):
        return next((value for (w, c, n, _), value in medians.items()
                     if (w, c, n) == (workload, config, workers)), None)
    for (workload, config, workers, queue), samples in sorted(groups.items()):
        values = sorted(row['elapsed_s'] for row in samples)
        # Linear-interpolated quantiles also support two-sample smoke tests.
        def quantile(fraction):
            index = (len(values) - 1) * fraction
            lower = int(index)
            upper = min(lower + 1, len(values) - 1)
            return values[lower] + (values[upper] - values[lower]) * (index - lower)
        elapsed = statistics.median(values)
        base_one = medians.get((workload, 'original', 1, 2))
        base_same = medians.get((workload, 'original', workers, 2 * workers))
        own_one = reference(workload, config, 1)
        gnu = reference(workload, 'gnu', 1)
        summary.append(dict(workload=workload, config=config, workers=workers, queue=queue,
                            samples=len(samples), bytes=samples[0]['bytes'], median_elapsed_s=elapsed,
                            q25_elapsed_s=quantile(.25), q75_elapsed_s=quantile(.75),
                            stdev_elapsed_s=statistics.stdev(values),
                            median_throughput_mib_s=statistics.median(r['throughput_mib_s'] for r in samples),
                            median_peak_rss_kib=statistics.median(r['peak_rss_kib'] for r in samples),
                            speedup_vs_original_1_worker=base_one / elapsed if base_one else '',
                            speedup_vs_original_same_workers=base_same / elapsed if base_same else '',
                            speedup_vs_gnu=gnu / elapsed if gnu else '',
                            speedup_vs_own_1_worker=own_one / elapsed if own_one else '',
                            efficiency_vs_own_1_worker=own_one / elapsed / workers if own_one else ''))
    with (out / 'summary.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=positive, nargs='+', default=list(range(1, 17)))
    parser.add_argument('--size-mib', type=positive, default=32)
    parser.add_argument('--repeats', type=positive, default=5)
    parser.add_argument('--warmups', type=positive, default=1)
    parser.add_argument('--width', type=positive, default=80)
    parser.add_argument('--queue-size', type=positive, help='new policies only; default 2 * workers, matching original')
    parser.add_argument('--batch-size', type=positive, default=32)
    parser.add_argument('--target-bytes', type=positive, default=16384)
    parser.add_argument('--workloads', nargs='+', choices=('short', 'uniform', 'mixed', 'skewed'),
                        default=['short', 'uniform', 'mixed', 'skewed'])
    parser.add_argument('--input', type=pathlib.Path, nargs='+', help='use existing files instead of synthetic workloads')
    parser.add_argument('--binary', type=pathlib.Path, help='default: build current code with make')
    parser.add_argument('--baseline', type=pathlib.Path, help='original parallel_fmt binary; otherwise build from git')
    parser.add_argument('--baseline-commit', default=BASELINE_COMMIT)
    parser.add_argument('--timeout', type=positive, default=300, help='seconds per invocation')
    parser.add_argument('--workload-seed', type=int, default=42)
    parser.add_argument('--seed', type=int, default=42, help='configuration execution order seed')
    parser.add_argument('--no-gnu', action='store_true')
    parser.add_argument('--no-plot', action='store_true', help='only write CSV; plot later')
    parser.add_argument('--output', type=pathlib.Path, help='new output directory; existing paths are never overwritten')
    args = parser.parse_args()
    if args.repeats < 2 or args.width > 2500:
        parser.error('at least 2 repeats and width <= 2500 required')
    if not shutil.which('/usr/bin/time') or (not args.no_gnu and not shutil.which('fmt')):
        parser.error('GNU time and (unless --no-gnu) GNU fmt are required')
    if args.input:
        if any(not p.is_file() for p in args.input):
            parser.error('every --input must be an existing file')
        if len({p.stem for p in args.input}) != len(args.input):
            parser.error('--input filenames must have distinct stems')
    if not args.no_plot:
        probe = subprocess.run([sys.executable, str(ROOT / 'benchmarks/plot_thread_scaling.py'), '--check'],
                               env=ENV)
        if probe.returncode:
            parser.error('plot dependency unavailable; install matplotlib or use --no-plot')
    workers = sorted(set(args.workers))
    out = (args.output or ROOT / 'benchmarks/thread_scaling' /
           datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')).resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.binary:
        binary = args.binary.resolve()
    else:
        subprocess.run(['make', 'parallel_fmt'], cwd=ROOT, env=ENV, check=True)
        binary = ROOT / 'parallel_fmt'
    baseline, baseline_info = original_binary(args, out)
    metadata = dict(started_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    platform=platform.platform(), logical_cpus=os.cpu_count(),
                    workers=workers, parallel_fmt_total_threads='workers + 1 (main)',
                    args={k: str(v) if isinstance(v, pathlib.Path) else
                          [str(x) for x in v] if k == 'input' and v else v for k, v in vars(args).items()},
                    baseline=baseline_info, binary_sha256=digest(binary), baseline_sha256=digest(baseline),
                    gnu_fmt_version=subprocess.check_output(['fmt', '--version'], text=True).splitlines()[0]
                    if not args.no_gnu else None,
                    queue_policy='original: 2*workers; new: ' + (str(args.queue_size) if args.queue_size else '2*workers'),
                    timing='perf_counter wall time includes GNU time/process launch; stdout=/dev/null; warm-cache')
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    configs = configurations(binary, baseline, workers, args)
    fields = ['workload', 'bytes', 'config', 'workers', 'queue', 'repeat', 'elapsed_s', 'user_s',
              'sys_s', 'peak_rss_kib', 'throughput_mib_s']
    rows = []
    rng = random.Random(args.seed)
    with tempfile.TemporaryDirectory(prefix='fmt-scaling-') as tmp, \
            (out / 'raw.csv').open('w', newline='') as raw, \
            (out / 'correctness.csv').open('w', newline='') as correctness:
        tmp = pathlib.Path(tmp)
        writer = csv.DictWriter(raw, fieldnames=fields)
        writer.writeheader()
        checks = csv.writer(correctness)
        checks.writerow(['workload', 'config', 'workers', 'queue', 'correct', 'sha256'])
        inputs = [(p.stem, p.resolve()) for p in args.input] if args.input else []
        if not args.input:
            for kind in dict.fromkeys(args.workloads):
                path = tmp / (kind + '.txt')
                generate(path, kind, args.size_mib * 1024**2, seed=args.workload_seed)
                inputs.append((kind, path))
        metadata['inputs'] = [dict(name=name, bytes=path.stat().st_size, sha256=digest(path)) for name, path in inputs]
        (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
        def execute(cmd, output):
            # A stderr pipe lets communicate(timeout) wait on EOF instead of
            # wait(timeout)'s polling sleep, which biases short wall timings.
            result = subprocess.run(cmd, stdout=output, stderr=subprocess.PIPE, env=ENV, timeout=args.timeout)
            if result.stderr:
                sys.stderr.buffer.write(result.stderr)
            result.check_returncode()
        with open(os.devnull, 'wb') as devnull:
            for name, path in inputs:
                print('Checking', name, flush=True)
                reference = tmp / 'reference'
                with reference.open('wb') as stream:
                    execute([str(baseline), '-w', str(args.width), str(path)], stream)
                expected = digest(reference)
                valid = []
                for config, j, queue, cmd in configs:
                    actual = tmp / 'actual'
                    with actual.open('wb') as stream:
                        execute([*cmd, str(path)], stream)
                    actual_hash = digest(actual)
                    matches = actual_hash == expected
                    checks.writerow([name, config, j, queue, matches, actual_hash])
                    correctness.flush()
                    if not matches:
                        if config == 'gnu':
                            print('GNU output differs from original code; excluding GNU timings for', name, flush=True)
                            continue
                        raise RuntimeError('Output mismatch: %s %s workers=%s' % (name, config, j))
                    valid.append((config, j, queue, cmd))
                    for _ in range(args.warmups):
                        execute([*cmd, str(path)], devnull)
                size = path.stat().st_size
                for repeat in range(args.repeats):
                    order = list(valid)
                    rng.shuffle(order)  # Interleave policies and worker counts each repetition.
                    for config, j, queue, cmd in order:
                        timefile = tmp / 'time'
                        start = time.perf_counter()
                        execute(['/usr/bin/time', '-f', '%U,%S,%M', '-o', str(timefile), *cmd, str(path)], devnull)
                        elapsed = time.perf_counter() - start
                        user, system, rss = timefile.read_text().strip().split(',')
                        row = dict(workload=name, bytes=size, config=config, workers=j, queue=queue, repeat=repeat,
                                   elapsed_s=elapsed, user_s=float(user), sys_s=float(system),
                                   peak_rss_kib=int(rss), throughput_mib_s=size / 1024**2 / elapsed)
                        writer.writerow(row)
                        rows.append(row)
                        raw.flush()
                    print('%s: repeat %d/%d (%d configurations)' % (name, repeat+1, args.repeats, len(valid)), flush=True)
    summarize(rows, out)
    metadata['completed_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    metadata['samples'] = len(rows)
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    if not args.no_plot:
        subprocess.run([sys.executable, str(ROOT / 'benchmarks/plot_thread_scaling.py'), str(out / 'summary.csv')],
                       env=ENV, check=True)
    print('Results:', out, flush=True)


if __name__ == '__main__':
    main()
