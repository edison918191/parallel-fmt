#!/usr/bin/env python3
"""Render thread-scaling summary CSV as standalone PNG and SVG figures."""
import argparse
import csv
import json
import math
import os
import pathlib
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=pathlib.Path, nargs='?')
    parser.add_argument('--output', type=pathlib.Path, help='default: plots beside summary.csv')
    parser.add_argument('--check', action='store_true', help='check matplotlib without plotting')
    args = parser.parse_args()
    os.environ.setdefault('MPLCONFIGDIR', str(pathlib.Path(tempfile.gettempdir()) / ('fmt-mpl-' + str(os.getuid()))))
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        parser.exit(1, 'Plotting requires matplotlib. Install with: python3 -m pip install matplotlib\n')
    if args.check:
        return
    if not args.summary:
        parser.error('summary.csv is required')
    with args.summary.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    required = {'workload', 'config', 'workers', 'queue', 'median_elapsed_s', 'q25_elapsed_s',
                'q75_elapsed_s', 'median_throughput_mib_s', 'median_peak_rss_kib',
                'speedup_vs_original_1_worker', 'speedup_vs_original_same_workers'}
    if not rows or not required.issubset(rows[0]):
        parser.error('expected a nonempty summary.csv from run_thread_scaling.py')
    seen = set()
    for row in rows:
        row['workers'] = int(row['workers'])
        key = (row['workload'], row['config'], row['workers'])
        if key in seen:
            parser.error('multiple queue settings for the same worker/config point; plot each sweep separately')
        seen.add(key)
    out = args.output or args.summary.parent / 'plots'
    out.mkdir(parents=True, exist_ok=True)
    metadata_path = args.summary.parent / 'metadata.json'
    metadata = json.loads(metadata_path.read_text()) if metadata_path.is_file() else {}
    params = metadata.get('args', {})
    labels = {'original': 'Original code (before changes)', 'single': 'Single',
              'fixed': 'Fixed (K=%s)' % params.get('batch_size', '?'),
              'adaptive': 'Adaptive (K=%s, target=%s B)' %
                          (params.get('batch_size', '?'), params.get('target_bytes', '?')),
              'gnu': 'GNU fmt (serial reference)'}
    colors = {'original': '#222222', 'single': '#4477aa', 'fixed': '#ee7733', 'adaptive': '#228833', 'gnu': '#999999'}
    metrics = [('elapsed', 'median_elapsed_s', 'Elapsed time (s)', 1),
               ('throughput', 'median_throughput_mib_s', 'Throughput (MiB/s)', 1),
               ('speedup', 'speedup_vs_original_1_worker', 'Speedup vs original (1 worker)', 1),
               ('relative_speedup', 'speedup_vs_original_same_workers', 'Speedup vs original (same workers)', 1),
               ('memory', 'median_peak_rss_kib', 'Peak RSS (MiB)', 1/1024),
               ('own_speedup', 'speedup_vs_own_1_worker', 'Speedup vs own 1 worker', 1),
               ('efficiency', 'efficiency_vs_own_1_worker', 'Efficiency (own speedup / workers)', 1),
               ('gnu_speedup', 'speedup_vs_gnu', 'Speedup vs GNU fmt', 1)]
    workloads = list(dict.fromkeys(row['workload'] for row in rows))
    preferred = ['short', 'uniform', 'mixed', 'skewed']
    workloads.sort(key=lambda name: (preferred.index(name) if name in preferred else len(preferred), name))
    ncols = min(2, len(workloads))
    nrows = math.ceil(len(workloads) / ncols)
    for filename, field, ylabel, scale in metrics:
        if not any(row.get(field) not in (None, '') for row in rows):
            print('Skipping', filename, '(reference worker count absent)')
            continue
        fig, axes = plt.subplots(nrows, ncols, figsize=(7*ncols, 4.4*nrows), squeeze=False)
        handles = {}
        for ax, workload in zip(axes.flat, workloads):
            selected = [r for r in rows if r['workload'] == workload]
            workers = sorted({r['workers'] for r in selected if r['config'] != 'gnu'})
            for config in ('original', 'single', 'fixed', 'adaptive', 'gnu'):
                series = sorted((r for r in selected if r['config'] == config and r.get(field) not in (None, '')),
                                key=lambda r: r['workers'])
                if not series or (config == 'gnu' and filename == 'relative_speedup'):
                    continue
                if config == 'gnu':
                    line = ax.axhline(float(series[0][field])*scale, color=colors[config], linestyle='--', label=labels[config])
                else:
                    x = [r['workers'] for r in series]
                    y = [float(r[field])*scale for r in series]
                    line, = ax.plot(x, y, marker='o', markersize=3, color=colors[config], label=labels[config])
                    if filename == 'elapsed':
                        ax.fill_between(x, [float(r['q25_elapsed_s']) for r in series],
                                        [float(r['q75_elapsed_s']) for r in series], color=colors[config], alpha=.13)
                handles[config] = line
            ax.set_title(workload)
            ax.set_xlabel('Worker threads (-j)\nparallel_fmt total threads = workers + 1')
            ax.set_ylabel(ylabel)
            ax.set_xticks(workers)
            ax.set_ylim(bottom=0)
            ax.grid(True, alpha=.25)
        for ax in list(axes.flat)[len(workloads):]:
            ax.set_visible(False)
        fig.legend(list(handles.values()), [h.get_label() for h in handles.values()],
                   loc='lower center', ncol=min(3, len(handles)), fontsize=9)
        queue = metadata.get('queue_policy', 'see metadata.json')
        title = 'Thread scaling — ' + ylabel
        if filename == 'elapsed':
            title += ' (shading: 25th–75th percentile)'
        fig.suptitle(title + '\n' + queue, fontsize=12)
        fig.tight_layout(rect=(0, .09, 1, .91))
        for extension in ('png', 'svg'):
            fig.savefig(out / (filename + '.' + extension), dpi=160)
        plt.close(fig)
    print('Plots:', out)


if __name__ == '__main__':
    main()
