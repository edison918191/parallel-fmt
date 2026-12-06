# Comparing frozen optimization candidates

`run_optimization.py` compares explicitly supplied executables on identical
paragraph workloads. It checks every configuration against the same absolute GNU
fmt executable before warmup and timing. It does not rebuild or modify candidates.
Use `run_external_eval.py` for the broader external-baseline campaign, pilot
selection, detailed diagnostics, and GNU Parallel joblog auditing.

Create a JSON array of variants with absolute executable paths:

```json
[
  {"name": "baseline", "binary": "/path/to/before/parallel_fmt"},
  {"name": "final_o2", "binary": "/path/to/after/parallel_fmt"},
  {"name": "final_o3", "binary": "/path/to/after/parallel_fmt_fast"},
  {"name": "throughput_k128", "binary": "/path/to/after/parallel_fmt_fast", "extra": ["--batch-size", "128"]},
  {"name": "gnu", "binary": "/usr/bin/fmt", "kind": "gnu"},
  {"name": "gp_4M", "binary": "/usr/bin/parallel", "kind": "gp", "block": "4M"}
]
```

The first variant is the project baseline for matched worker/policy speedups. It
is distinct from GNU fmt. Pthreads variants receive width80, Q=2W, and K32 unless
explicitly overridden by `extra`. GNU fmt runs once per workload/repeat. GNU
Parallel uses actual `--pipepart -a FILE -k -j W --recend` blank-line records;
block size is supplied in the configuration, not selected by this runner. This
record rule is suitable only when correctness checks pass. GP process-tree CPU
and RSS are unmeasured and left blank.

```sh
python3 benchmarks/run_optimization.py --config /tmp/variants.json \
  --output benchmarks/runs/my_new_comparison --inputs /tmp/fmt-inputs \
  --size-mib 100 --seed 43 --workers 4 8 --modes fixed adaptive --repeats 10
python3 benchmarks/plot_optimization.py benchmarks/runs/my_new_comparison
```

Output directories must be new. Input filenames identify workload, seed and
requested size; actual sizes and SHA-256 values are recorded. Existing matching
filenames are reused, so use an empty input directory for independent regeneration.
The four default families come from `run_batching.generate`; optional
`--workloads continuous` creates a single paragraph to expose task granularity.
Generation stops at a record boundary and can exceed the requested size.

Each configuration gets a separate exact-output hash check and warmup. Seeded
shuffling interleaves configurations within each repeated round. Timed stdin is
seekable, stdout is `/dev/null`, locale is C, and detailed runtime instrumentation
is disabled. Wall time includes startup and GNU time wrapper overhead. The runner
records individual timings, user/system time, RSS, commands, stderr, source and
executable hashes, available build commands, tool identity, its own source copy,
median and IQR. `speedup` is a ratio of matching medians; it is not a confidence
interval or universal speedup claim. Keep the complete campaign directory and
`collect_environment.sh` output with each evaluation. No benchmark, compilation,
test or plotting job should overlap timing.

Plots export PNG240dpi, PDF, SVG and their source summary CSV. The plotting helper
checks correctness status and total sample counts; it does not replace the more
extensive audit tool for external campaigns. Exploratory tuning and held-out
validation must use separate directories and be described separately.
