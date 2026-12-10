#!/usr/bin/env python3
"""Render the presentation scaling, baseline and scheduling figures."""
import argparse
import csv
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

WORKLOADS = {
    "small_uniform": "10 MiB · Uniform",
    "large_uniform": "100 MiB · Uniform",
    "large_skewed": "100 MiB · Uneven",
}
METHODS = {
    "gnu_fmt": ("GNU fmt", "#606e7b"),
    "gnu_parallel": ("GNU Parallel", "#ab701f"),
    "static": ("Static + single", "#70659e"),
    "dynamic": ("Dynamic + single", "#36699d"),
    "adaptive": ("Dynamic + adaptive", "#087773"),
}
MARKERS = ["s", "v", "^", "D", "o"]
THREADS = [1, 2, 4, 8]


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def save(fig, stem, crop=True):
    for ext in ("png", "svg"):
        fig.savefig(stem.with_suffix(f".{ext}"), dpi=155, bbox_inches="tight" if crop else None)
    plt.close(fig)


def grid(axis):
    axis.set_axisbelow(True)
    axis.grid(axis="y", color="#e2e8ee", linewidth=0.8)


def aligned_comparison(total, output):
    figure_size = (16, 5.67)

    def measurement(workload, method, workers):
        run = total[workload, 80, method, workers, "4M" if method == "gnu_parallel" else ""]
        if run["status"] != "MATCH":
            raise ValueError(f"Incorrect output for {workload}, {method}, {workers}")
        return run

    fig, axes = plt.subplots(1, 3, figsize=figure_size, sharey=True)
    fig.subplots_adjust(left=.067, right=.986, bottom=.237, top=.885, wspace=.13)
    highest_speedup = 1
    for axis, (workload, title) in zip(axes, WORKLOADS.items(), strict=True):
        axis.set_title(title, loc="left", fontweight="bold", fontsize=18, pad=13)
        axis.axhline(1, color=METHODS["gnu_fmt"][1], linestyle="--", linewidth=1.7, label="GNU fmt")
        for marker, (method, (label, color)) in zip(MARKERS[1:], list(METHODS.items())[1:], strict=True):
            speedups = [float(measurement(workload, method, n)["speedup_vs_gnu"]) for n in THREADS]
            highest_speedup = max(highest_speedup, *speedups)
            axis.plot(THREADS, speedups, marker=marker, markersize=7.1, linewidth=2.55, color=color,
                      label="GNU Parallel (4 MiB)" if method == "gnu_parallel" else label)
        axis.set_xlim(.65, 8.4)
        axis.set_xticks(THREADS)
        axis.tick_params(axis="both", labelsize=14, length=4.5)
        grid(axis)
    max_tick = max(6, math.ceil(highest_speedup))
    axes[0].set_ylim(0, max_tick)
    axes[0].set_yticks(range(max_tick + 1))
    axes[0].set_ylabel("Speedup vs. sequential GNU fmt (×)", fontsize=15, labelpad=10)
    fig.text(.52, .133, "Workers / jobs", ha="center", fontsize=15)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(.52, .022), ncol=5,
               frameon=False, fontsize=13.3, handlelength=2.35, columnspacing=1.65)
    save(fig, output / "scaling", crop=False)

    fig, axes = plt.subplots(1, 2, figsize=figure_size, sharex=True)
    fig.subplots_adjust(left=.13, right=.982, top=.878, bottom=.176, wspace=.32)
    methods = (("gnu_fmt", 1), ("gnu_parallel", 4), ("adaptive", 4))
    labels = ("GNU fmt\n(sequential)", "GNU Parallel\n(4 MiB)", "parallel-fmt\n(adaptive)")
    colors = [METHODS[method][1] for method, _ in methods]
    highest_time = 0
    for axis, (workload, title) in zip(axes, list(WORKLOADS.items())[1:], strict=True):
        axis.set_title(title, loc="left", fontweight="bold", fontsize=18, pad=13)
        timings = [float(measurement(workload, method, n)["median_ms"]) for method, n in methods]
        highest_time = max(highest_time, *timings)
        bars = axis.barh(range(3), timings, color=colors, height=.52)
        axis.set_yticks(range(3), labels, fontsize=14)
        axis.tick_params(axis="y", length=0, pad=10)
        axis.set_ylim(2.62, -.61)
        axis.tick_params(axis="x", labelsize=14)
        axis.spines["left"].set_visible(False)
        axis.bar_label(bars, labels=[f"{ms:.1f}" for ms in timings], padding=7, fontsize=15)
        axis.set_axisbelow(True)
        axis.grid(axis="x", color="#e2e8ee", linewidth=.8)
    axes[0].set_xlim(0, highest_time * 1.16)
    fig.text(.55, .062, "Median elapsed time (ms) · lower is better", ha="center", fontsize=15)
    save(fig, output / "baseline", crop=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--scaling-only", action="store_true",
                        help="render the 4 MiB scalability and baseline comparison")
    args = parser.parse_args()
    output = args.run / "figures"
    output.mkdir(exist_ok=True)
    total = {(row["workload"], int(row["width"]), row["method"], int(row["workers"]),
              row["block"]): row for row in rows(args.run / "summary.csv")}

    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10, "axes.spines.top": False,
        "axes.spines.right": False, "axes.edgecolor": "#a9b5bf",
        "axes.titlecolor": "#1c354a", "text.color": "#1c354a",
    })
    if args.scaling_only:
        aligned_comparison(total, output)
        return

    selected = {
        row["method"]: row for row in rows(args.run / "pipeline_metrics.csv")
        if row["workload"] == "large_skewed" and row["width"] == "80" and row["workers"] == "4"
    }
    memory = {
        row["method"]: row for row in rows(args.run / "sampled_tree_memory.csv")
        if row["workload"] == "large_skewed" and row["width"] == "80"
    }
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.5), layout="constrained")
    fig.suptitle("Diagnostics · 100 MiB uneven · width 80 · 4 workers / jobs",
                 fontsize=15, fontweight="bold")
    policies = list(selected)
    policy_names = [METHODS[method][0].replace(" + ", "\n+ ") for method in policies]
    policy_colors = [METHODS[method][1] for method in policies]
    for index, (key, title, unit) in enumerate([
        ("mean_worker_idle_pct", "Worker wait", "% of worker lifetime"),
        ("writer_wait_ms", "Ordered writer wait", "ms"),
    ]):
        axis = axes[index]
        numbers = [float(selected[method][key]) for method in policies]
        axis.bar(policy_names, numbers, color=policy_colors)
        axis.bar_label(axis.containers[0], fmt="%.1f", padding=3)
        axis.set_ylim(0, max(numbers) * 1.2)
        axis.set_title(title, loc="left", fontweight="bold")
        axis.set_ylabel(unit)
    axis = axes[2]
    axis.set_title("Sampled peak tree RSS", loc="left", fontweight="bold")
    axis.set_ylabel("MiB")
    memory_names = [METHODS[method][0].replace(" + ", "\n+ ").replace("GNU ", "GNU\n")
                    for method in memory]
    numbers = [float(row["sampled_tree_peak_rss_kib"]) / 1024 for row in memory.values()]
    axis.bar(memory_names, numbers, color=[METHODS[method][1] for method in memory])
    axis.bar_label(axis.containers[0], fmt="%.1f", padding=3)
    axis.set_ylim(0, max(numbers) * 1.2)
    axis.tick_params(axis="x", labelsize=8)
    for axis in axes:
        grid(axis)
    save(fig, output / "diagnostics")


if __name__ == "__main__":
    main()
