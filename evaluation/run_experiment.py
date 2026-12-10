#!/usr/bin/env python3
"""Run the presentation scaling, baseline and scheduling experiments."""
import argparse
import csv
import datetime
import filecmp
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shlex
import shutil
import statistics
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
INPUTS = Path(__file__).resolve().parent / "datasets"
REVISION = "df576f722abb7e165502c66f4859f3feb7b097ec"
ENV = dict(os.environ, LC_ALL="C")
MIB = 1024 ** 2
WORKERS = (1, 2, 4, 8)
POLICIES = {
    "static": ("static", "single"),
    "dynamic": ("dynamic", "single"),
    "adaptive": ("dynamic", "adaptive"),
}
ALIGNED_BLOCK = "4M"
TIME = "/usr/bin/time"
MEASURE = "%e,%U,%S,%M,%w,%c"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def csv_write(path, rows):
    if rows:
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def json_write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def first_difference(reference, actual):
    offset = 0
    with reference.open("rb") as ref, actual.open("rb") as out:
        while True:
            a, b = ref.read(MIB), out.read(MIB)
            if a != b:
                index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y),
                             min(len(a), len(b)))
                return offset + index
            if not a:
                return None
            offset += len(a)


def execute(command, source, target):
    with source.open("rb") as stdin, target.open("wb") as stdout:
        return subprocess.run(command, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE,
                              env=ENV, timeout=300)


def matrix(workload, width, binary, fmt, parallel, scaling_only=False):
    fmt_command = [fmt, "-w", str(width)]
    yield dict(workload=workload, width=width, method="gnu_fmt", workers=1, block=""), fmt_command
    workers_for_width = WORKERS if scaling_only else (4,)
    block_for_scaling = ALIGNED_BLOCK if scaling_only else "1M"
    configs = [(w, block_for_scaling) for w in workers_for_width]
    for workers, block in configs:
        command = [parallel, "--will-cite", "--pipe", "-k", "-j", str(workers),
                   "--recend", r"\n\n", "--block", block, shlex.join(fmt_command)]
        yield dict(workload=workload, width=width, method="gnu_parallel",
                   workers=workers, block=block), command
    for method, (scheduler, batch) in POLICIES.items():
        for workers in workers_for_width:
            command = [
                str(binary), "-w", str(width), "-j", str(workers),
                "--pipeline", "stream", "--scheduler", scheduler, "--batch", batch,
                "--queue-size", str(2 * workers), "--batch-size", "32", "--target-bytes", "16384",
            ]
            yield dict(workload=workload, width=width, method=method,
                       workers=workers, block=""), command


def config_id(row):
    return "-".join(str(row[k]) for k in ("workload", "width", "method", "workers", "block")).rstrip("-")


def tree_rss(pid):
    """Sum process RSS once per process, including descendants of every thread."""
    pending = [pid]
    visited = set()
    total_kib = 0
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        base = Path(f"/proc/{current}")
        try:
            total_kib += int((base / "statm").read_text().split()[1]) * (os.sysconf("SC_PAGE_SIZE") // 1024)
            for thread in (base / "task").iterdir():
                try:
                    pending.extend(int(child) for child in (thread / "children").read_text().split())
                except FileNotFoundError:
                    pass
        except (FileNotFoundError, ProcessLookupError, IndexError):
            pass
    return total_kib


def profile_memory(command, source, logfile):
    """One independent process-tree RSS run, sampled about every 10 ms."""
    with source.open("rb") as stdin, logfile.open("wb") as stderr:
        with subprocess.Popen(command, stdin=stdin, stdout=subprocess.DEVNULL, stderr=stderr,
                              env=ENV) as process:
            peak = samples = 0
            deadline = time.monotonic() + 300
            while process.poll() is None:
                peak = max(peak, tree_rss(process.pid))
                samples += 1
                if time.monotonic() > deadline:
                    process.kill()
                    raise subprocess.TimeoutExpired(command, 300)
                time.sleep(0.010)
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
    return peak, samples


def diag_workers(key, detail):
    workers = detail["workers"]
    if not (detail["submitted"] == detail["claimed"] == detail["written"] and
            sum(w["tasks"] for w in workers) == detail["tasks"]):
        raise RuntimeError(f"Unbalanced scheduler counters: {key}")
    return dict(
        **key, tasks=detail["tasks"], batches=detail["submitted"],
        measured_threads=detail["worker_threads"], active_workers=sum(w["tasks"] > 0 for w in workers),
        parse_ms=detail["parse_ns"] / 1e6, input_assembly_ms=detail["input_read_ns"] / 1e6,
        batch_selection_ms=detail["batch_select_ns"] / 1e6, submit_ms=detail["submit_ns"] / 1e6,
        format_worker_ms=sum(w["worker_format_ns"] for w in workers) / 1e6,
        claim_wait_worker_ms=sum(w["claim_wait_ns"] for w in workers) / 1e6,
        publish_worker_ms=sum(w["complete_ns"] for w in workers) / 1e6,
        mean_worker_idle_pct=statistics.mean(w["idle_ratio"] for w in workers) * 100,
        writer_wait_ms=detail["writer_wait_ns"] / 1e6,
        writer_hol_wait_ms=detail["hol_wait_ns"] / 1e6,
        peak_outstanding_input_bytes=detail["peak_outstanding_input_bytes"],
    )


def version(cmd):
    return subprocess.check_output(cmd, text=True, env=ENV).splitlines()[0]


def executable(name):
    path = shutil.which(name)
    if path is None:
        raise SystemExit(f"Missing executable: {name}")
    return str(Path(path).resolve())


def median(rows, experiment_key, field):
    values = [float(r[field]) for r in rows if config_id(r) == experiment_key]
    return statistics.median(values) if values else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fmt", required=True, help="GNU fmt 8.32")
    parser.add_argument("--parallel", default="parallel")
    parser.add_argument("--time", default=TIME, help="path to GNU Time")
    parser.add_argument("--datasets", type=Path, default=INPUTS)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--scaling-only", action="store_true",
                        help="run the 80-column scalability and baseline comparison with 4 MiB GNU Parallel blocks")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("at least one repeat is required")
    fmt, parallel, timer = executable(args.fmt), executable(args.parallel), executable(args.time)
    fmt_version, gp_version = version([fmt, "--version"]), version([parallel, "--version"])
    if fmt_version != "fmt (GNU coreutils) 8.32" or not gp_version.startswith("GNU parallel "):
        parser.error(f"expected GNU fmt 8.32 and GNU Parallel, found {fmt_version} / {gp_version}")

    output = args.output.resolve()
    output.mkdir(parents=True)
    for child in ("datasets", "logs", "joblogs", "diagnostics"):
        (output / child).mkdir()
    datasets = json.loads((args.datasets / "manifest.json").read_text())
    if not args.scaling_only:
        datasets = {"large_skewed": datasets["large_skewed"]}
    for workload, metadata in datasets.items():
        archive = args.datasets / Path(metadata["archive"]).name
        if digest(archive) != metadata["archive_sha256"]:
            raise RuntimeError(f"Archived input checksum differs: {workload}")
        shutil.copyfile(archive, output / "datasets" / archive.name)
    shutil.copyfile(args.datasets / "manifest.json", output / "datasets/manifest.json")

    build = ["make", "parallel_fmt", "CC=gcc", "CPPFLAGS=-D_POSIX_C_SOURCE=200809L",
             "CFLAGS=-std=c11 -O2 -Wall -Wextra -Wpedantic",
             "THREAD_FLAGS=-pthread", "LDFLAGS=", "LDLIBS="]
    environment = dict(revision=REVISION, platform=platform.platform(), build=build,
                       compiler=version(["gcc", "--version"]), gnu_time=version([timer, "--version"]),
                       gnu_time_path=timer,
                       fmt=dict(path=fmt, version=fmt_version, sha256=digest(Path(fmt))),
                       parallel=dict(path=parallel, version=gp_version, sha256=digest(Path(parallel))),
                       cpu=next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo")
                                .read_text().splitlines() if line.startswith("model name")),
                       available_cpus=len(os.sched_getaffinity(0)), repeats=args.repeats, locale="C",
                       started_at=datetime.datetime.now(ZoneInfo("Asia/Taipei")).isoformat())
    if args.scaling_only:
        environment.update(width=80, gnu_parallel_block=ALIGNED_BLOCK)
    checks, raw, metrics, job_counts, memory, planned = [], [], [], [], [], []
    rng = random.Random(832)
    sink = Path(os.devnull)
    with tempfile.TemporaryDirectory(prefix="parallel-fmt-proposal-") as directory:
        temp = Path(directory)
        archive = subprocess.check_output(["git", "archive", REVISION], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", temp], input=archive, check=True)
        build_result = subprocess.run(build, cwd=temp, env=ENV, capture_output=True)
        (output / "logs/build.txt").write_bytes(build_result.stdout + build_result.stderr)
        build_result.check_returncode()
        binary = temp / "parallel_fmt"
        environment["binary_sha256"] = digest(binary)
        json_write(output / "environment.json", environment)
        source, ref, actual = (temp / name for name in ("input", "reference", "actual"))
        timefile = temp / "time.csv"
        for workload, item in datasets.items():
            with gzip.open(output / item["archive"], "rb") as packed, source.open("wb") as plain:
                shutil.copyfileobj(packed, plain)
            if source.stat().st_size != item["bytes"] or digest(source) != item["sha256"]:
                raise RuntimeError(f"Uncompressed input mismatch: {workload}")
            for width in (80,):
                runnable = []
                for key, cmd in matrix(workload, width, binary, fmt, parallel, args.scaling_only):
                    name = config_id(key)
                    planned.append(dict(**key, argv=cmd))
                    baseline = key["method"] == "gnu_fmt"
                    parallel_run = key["method"] == "gnu_parallel"
                    joblog = output / "joblogs" / f"{name}.tsv"
                    check_cmd = [cmd[0], "--joblog", str(joblog), *cmd[1:]] if parallel_run else cmd
                    target = ref if baseline else actual
                    result = execute(check_cmd, source, target)
                    (output / "logs" / f"{name}.stderr").write_bytes(result.stderr)
                    if baseline:
                        result.check_returncode()
                        reference_hash = digest(ref)
                        if width == 80 and reference_hash != item["gnu_output_sha256"]:
                            raise RuntimeError(f"GNU reference differs from Experiment 1: {workload}")
                    status = ("ERROR" if result.returncode else
                              "MATCH" if filecmp.cmp(ref, target, shallow=False) else "DIFF")
                    checks.append(dict(**key, status=status, exit_code=result.returncode,
                                       first_difference=first_difference(ref, target) if status == "DIFF" else "",
                                       sha256=digest(target), reference_sha256=reference_hash))
                    csv_write(output / "correctness.csv", checks)
                    json_write(output / "commands.json", planned)
                    print(name, status, flush=True)
                    if status != "MATCH":
                        shutil.copyfile(target, output / "logs" / f"{name}.actual")
                        continue
                    if parallel_run:
                        with joblog.open(newline="") as stream:
                            jobs = list(csv.DictReader(stream, delimiter="\t"))
                        if not jobs or any(row["Exitval"] != "0" or row["Signal"] != "0" for row in jobs):
                            raise RuntimeError(f"Bad joblog: {name}")
                        job_counts.append(dict(**key, jobs=len(jobs)))
                    execute(cmd, source, sink).check_returncode()
                    runnable.append((key, cmd))

                for repeat in range(1, args.repeats + 1):
                    order = runnable.copy()
                    rng.shuffle(order)
                    for key, cmd in order:
                        start = time.perf_counter_ns()
                        result = execute([timer, "-f", MEASURE, "-o", str(timefile), *cmd], source, sink)
                        elapsed_ms = (time.perf_counter_ns() - start) / 1e6
                        result.check_returncode()
                        elapsed_s, user_s, system_s, rss_kib, voluntary, involuntary = timefile.read_text().strip().split(",")
                        raw.append(dict(**key, repeat=repeat, elapsed_ms=elapsed_ms,
                                        gnu_time_elapsed_s=elapsed_s, user_s=user_s, system_s=system_s,
                                        max_process_rss_kib=rss_kib, voluntary_switches=voluntary,
                                        involuntary_switches=involuntary, mib_per_s=item["bytes"] / MIB / (elapsed_ms / 1000),
                                        cpu_cores=(float(user_s) + float(system_s)) / (elapsed_ms / 1000)))
                    csv_write(output / "samples.csv", raw)
                    print(workload, width, f"timed {repeat}/{args.repeats}", flush=True)

                csv_write(output / "job_counts.csv", job_counts)
                if args.scaling_only:
                    continue
                for key, cmd in runnable:
                    method, workers, block = key["method"], key["workers"], key["block"]
                    name = config_id(key)
                    if method in POLICIES:
                        result = execute([*cmd, "--stats-detail"], source, actual)
                        result.check_returncode()
                        if not filecmp.cmp(ref, actual, shallow=False):
                            raise RuntimeError(f"Diagnostic output differs: {name}")
                        detail = json.loads(result.stderr)
                        json_write(output / "diagnostics" / f"{name}.json", detail)
                        metrics.append(diag_workers(key, detail))
                    # A matched, representative subset for multi-process peak memory.
                    if width == 80 and (method == "gnu_fmt" or
                          (workers == 4 and (method in POLICIES or block == "1M"))):
                        peak, count = profile_memory(cmd, source, output / "logs" / f"{name}.rss.stderr")
                        memory.append(dict(**key, sampled_tree_peak_rss_kib=peak, samples=count))
                csv_write(output / "pipeline_metrics.csv", metrics)
                csv_write(output / "sampled_tree_memory.csv", memory)

    times = {config_id(key): median(raw, config_id(key), "elapsed_ms") for key in checks}
    results = []
    for check in checks:
        key = {k: check[k] for k in ("workload", "width", "method", "workers", "block")}
        name = config_id(key)
        matched_rows = [r for r in raw if config_id(r) == name]
        wall = times[name]
        gnu = times[config_id(dict(key, method="gnu_fmt", workers=1, block=""))]
        one = times.get(config_id(dict(key, workers=1)), "")
        speedup = one / wall if wall and one else ""
        results.append(dict(**key, status=check["status"], repeats=len(matched_rows), median_ms=wall,
                            throughput_mib_s=datasets[key["workload"]]["bytes"] / MIB / (wall / 1000) if wall else "",
                            speedup_vs_gnu=gnu / wall if wall else "", speedup_vs_own_1=speedup,
                            parallel_efficiency=speedup / key["workers"] if speedup else "",
                            median_cpu_cores=median(raw, name, "cpu_cores"),
                            median_max_process_rss_kib=median(raw, name, "max_process_rss_kib")))
    csv_write(output / "summary.csv", results)
    environment["completed_at"] = datetime.datetime.now(ZoneInfo("Asia/Taipei")).isoformat()
    json_write(output / "environment.json", environment)
    print(f"Saved {len(raw)} timings, {len(checks)} configurations, {len(metrics)} pipeline profiles to {output}", flush=True)


if __name__ == "__main__":
    main()
