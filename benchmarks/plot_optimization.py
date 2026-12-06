#!/usr/bin/env python3
"""Plot a completed run_optimization.py campaign from its recorded summaries."""
import argparse
import csv
import pathlib
import shutil

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=pathlib.Path)
    args = parser.parse_args()
    directory = args.directory.resolve()
    with (directory / 'summary.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    with (directory / 'correctness.csv').open() as stream:
        assert all(r['status'] == 'MATCH' for r in csv.DictReader(stream)), 'invalid output'
    with (directory / 'raw.csv').open() as stream:
        assert sum(int(r['n']) for r in rows) == sum(1 for _ in csv.DictReader(stream))
    output = directory / 'plots'
    output.mkdir(exist_ok=True)
    shutil.copy2(directory / 'summary.csv', output / 'source_summary.csv')
    workloads = list(dict.fromkeys(r['workload'] for r in rows))
    panels = sorted({(int(r['workers']), r['mode']) for r in rows
                     if r['mode'] != 'reference'})
    variants = list(dict.fromkeys(r['variant'] for r in rows))
    colors = dict(zip(variants, plt.get_cmap('tab10').colors))

    def find(workload, name, workers, mode):
        candidates = [r for r in rows if r['workload'] == workload and r['variant'] == name]
        exact = next((r for r in candidates if int(r['workers']) == workers
                      and r['mode'] in (mode, 'reference')), None)
        if exact:
            return exact
        # A single reference process (GNU fmt) serves every worker panel.
        # A GP W1 result must not shadow its separate W2/W4/... results.
        if len(candidates) == 1 and candidates[0]['mode'] == 'reference':
            return candidates[0]
        return None

    for measure in ('elapsed', 'speedup', 'memory'):
        names = [v for v in variants if measure != 'speedup' or v.startswith('final_') or v.startswith('throughput_')]
        if measure == 'memory':
            names = [v for v in names if any(r['variant'] == v and r['rss_kib'] for r in rows)]
        figure, axes = plt.subplots(len(panels), 1, figsize=(12, max(3, 3 * len(panels))), squeeze=False)
        for ax, (workers, mode) in zip(axes.flat, panels):
            width = .8 / len(names)
            for index, name in enumerate(names):
                values, low, high = [], [], []
                for workload in workloads:
                    row = find(workload, name, workers, mode)
                    key = {'elapsed': 'median_s', 'speedup': 'speedup', 'memory': 'rss_kib'}[measure]
                    value = float(row[key]) if row and row[key] else float('nan')
                    if measure == 'memory':
                        value /= 1024
                    values.append(value)
                    low.append(value - float(row['q25_s']) if row and measure == 'elapsed' else 0)
                    high.append(float(row['q75_s']) - value if row and measure == 'elapsed' else 0)
                positions = np.arange(len(workloads)) + (index - (len(names)-1)/2) * width
                ax.bar(positions, values, width, color=colors[name], label=name,
                       yerr=[low, high] if measure == 'elapsed' else None, capsize=2)
            ax.set_xticks(np.arange(len(workloads)))
            ax.set_xticklabels(workloads)
            ax.set_title('Requested workers=%d; %s' % (workers, mode))
            ax.set_ylabel({'elapsed': 'Median wall time (s); bars: IQR',
                           'speedup': 'Baseline median / candidate median',
                           'memory': 'Median process maximum RSS (MiB)'}[measure])
            ax.grid(axis='y', alpha=.2)
            ax.set_axisbelow(True)
            if measure == 'speedup':
                ax.axhline(1, color='black', linewidth=.8)
        handles, labels = axes[0, 0].get_legend_handles_labels()
        figure.legend(handles, labels, loc='upper center', ncol=min(6, len(names)))
        figure.tight_layout(rect=(0, 0, 1, .96))
        for extension in ('png', 'pdf', 'svg'):
            figure.savefig(output / (measure + '.' + extension), dpi=240)
        plt.close(figure)
    (output / 'figure_captions.md').write_text(
        '# Optimization comparison figures\n\n'
        'Source: source_summary.csv and the campaign raw.csv/correctness.csv. '
        'Times include process startup, input and ordered output to /dev/null; '
        'correctness and warmups run separately. Timing error bars show the '
        '25th–75th percentiles, not confidence intervals.\n\n'
        'Speedup compares matching worker count and batch policy with the '
        'pre-optimization project binary. throughput_k128 also changes K and '
        'uses O3; it is a configuration tradeoff. GNU fmt is one process. '
        'GNU Parallel uses --pipepart and maximum jobs equal to workers.\n\n'
        'Memory is per-process maximum RSS. GNU Parallel process-tree RSS and '
        'CPU are unmeasured and omitted. Cache limits do not bound process RSS.\n')
    print(output)


if __name__ == '__main__':
    main()
