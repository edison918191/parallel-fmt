# Part 3: Scheduler, ordered Writer, and batching

Part 3 separates scheduling and output handling from the Pthreads driver.
The parser still produces paragraph-aware byte ranges, and workers still format
each range separately using thread-local formatting state. Batching groups
adjacent tasks for dispatch; it preserves each task's boundaries and metadata.

This document summarizes the implementation, command-line options, and
development tools.

## Modules and execution flow

| File | Responsibility |
| --- | --- |
| `parallel_fmt.c` | Parse options, prepare input, create workers, submit batches, drain output, and clean up. |
| `parser.c` / `parser.h` | Produce ordered task ranges and formatting context. |
| `formatter.c` / `formatter.h` | Format one task using private thread-local state. |
| `scheduler.c` / `scheduler.h` | Select batch sizes, manage the bounded ring, assign work, and publish completion. |
| `writer.c` / `writer.h` | Wait for the next batch in input order, write its results, and retire its slot. |
| `metrics.c` / `metrics.h` | Collect optional pipeline and per-worker diagnostics. |

The main thread parses the input before dispatching work. Nonseekable input,
such as a pipe, is saved in a temporary file so task ranges can be read later.
The main thread is both the sole submitter and the ordered writer. Workers may
finish out of order; output is emitted in original batch and task order.

Each `Task` stores an ID, byte offsets, `tabs_before` history, and
`tabs_in_lookahead` for a tab consumed in the following line's indentation.
These metadata travel with every task through every batch policy.

The ring bounds outstanding batches, including completed batches awaiting
output. Its capacity is measured in batches, so it is not a fixed byte limit.
The complete parser task list is also retained in memory.

## Build and run

Validated on Ubuntu 20.04.6 x86_64 with GCC 9.4.0, Python 3.8.10, GNU fmt
8.30, GNU Parallel 20161222 and GNU time 1.7. Other Linux distributions and
architectures, including WSL2, remain unvalidated. Native Windows/macOS are
outside this workflow. `open_memstream`, POSIX `off_t` and Pthreads require
the feature macros and thread flags in the Makefile.

From the project root, check dependencies, then build from source:

```sh
./setup.sh
make clean && make
./parallel_fmt -j 4 -w 40 tests/input.txt
./parallel_fmt -j 8 --batch fixed --batch-size 16 tests/input.txt
./parallel_fmt -j 8 --batch adaptive --target-bytes 16384 --queue-size 16 tests/input.txt
./parallel_fmt -j 4 --scheduler static --batch size tests/input.txt
cat tests/input.txt | ./parallel_fmt -j 2 -w 40
```

`./setup.sh` does not install packages. On Ubuntu/Debian, `./setup.sh --install`
explicitly requests apt installation. Plotting is optional for the C build:
use `python3 -m venv .venv`, then `.venv/bin/pip install -r requirements.txt`
(Matplotlib and NumPy).
Activate it with `. .venv/bin/activate` before running Python plotting tools.
The optional `constraints-linux-py38.txt` records the tested host versions;
it is not a universal lock for other Python/OS combinations.

The compiler, preprocessor, compile/link flags and libraries are configurable via
`CC`, `CPPFLAGS`, `CFLAGS`, `THREAD_FLAGS`, `LDFLAGS` and `LDLIBS`. No default
`-march=native` or prebuilt binary is required.

The defaults are 4 workers, width 75, dynamic scheduling, one task per batch,
and a queue capacity of twice the worker count. `--batch-size` defaults to 32
and `--target-bytes` to 16384. Use `./parallel_fmt --help` for the option list.

## Scheduling and batch policies

`--scheduler dynamic` lets an available worker claim the next batch.
`--scheduler static` assigns batch IDs cyclically to workers using
`batch_id % worker_count`. Both preserve ordered output.

| `--batch` | Selection rule |
| --- | --- |
| `single` | One task per batch. |
| `fixed` | At most `--batch-size` tasks. |
| `size` | At most `--batch-size` tasks, subject to the target byte budget. |
| `queue` | Adjust the task cap according to queued work: one quarter of the base cap when empty, the base cap normally, and twice the base cap at high occupancy. |
| `adaptive` | Keep the task cap and adjust the target byte budget: one quarter when empty, the base budget normally, and twice the base budget at high occupancy. |

Let K=`--batch-size`, B=`--target-bytes`, Q=`--queue-size`. Reduced values
are `max(1, floor(K/4))` or `max(1, floor(B/4))`. High queue mode uses
`2K` (overflow rejected); high adaptive mode uses `min(SIZE_MAX, 2B)`.
`single`, `fixed`, and `queue` do not apply a byte budget. `size` uses B.
All policies stop at EOF; oversized first tasks remain indivisible.

Queued work means submitted batches that workers have not claimed. High
occupancy starts at half the ring capacity, rounded up. Reduced caps and
budgets have a minimum of one. Byte-budget policies always accept at least one
task, including a task larger than the budget. The final batch may be smaller.

## Synchronization and ownership

Scheduler counters and completion publication are protected by a mutex.
Dynamic workers wait for unclaimed work or stop; static workers wait for their
next owned slot generation or stop. The writer waits for the oldest outstanding
batch to become ready or for stop. Condition-variable waits recheck predicates.
Formatting and output writes run outside the scheduler lock. When the ring is
full, the main thread writes and retires the oldest batch before preparing more
work.

A successful submission transfers the batch to the scheduler and clears the
caller's batch descriptor. A failed submission leaves ownership with the
caller. Workers release task input after formatting; the writer releases output
and batch storage when retiring a batch. Error handling stops the scheduler,
wakes waiters, and joins started workers before destroying shared storage.

## Runtime diagnostics

```sh
./parallel_fmt --stats tests/input.txt > /tmp/fmt-output.txt
./parallel_fmt --stats-detail tests/input.txt > /tmp/fmt-output.txt
```

`--stats` writes task counts, batch counts and sizes, and queue-full events to
standard error. `--stats-detail` writes a JSON record with pipeline timing,
wait observations, per-worker activity, and outstanding input-byte accounting.
Formatted text stays on standard output. Detailed timing is opt-in.

Worker times overlap and should not be added to obtain end-to-end runtime.
Wait observations include synchronization overhead; outstanding input bytes
are logical accounting rather than process RSS.

## Tests and benchmark tools

```sh
./run_tests.sh
# Optional additional standalone ASan/UBSan/LSan pass:
./run_tests.sh --sanitizers
# Individual targets:
make test
make test-faults
python3 tests/test_tab_state.py
```

`make test` covers parser context, formatting regression, deterministic batch
selection, ordered pipeline behavior, batching, and GNU compatibility checks.
`make test-faults` exercises failure handling with allocation/thread/I/O fault
injection and sanitizers. These tools require Python 3; fault tests also use
GCC sanitizer and linker-wrapper support.

`python3 tests/test_phase2.py` checks later scheduling and diagnostics features.
`python3 tests/test_final_eval.py` checks benchmark timeout handling, result
filtering, and resume behavior. Compatibility remains scoped to the implemented
formatting mode. Historical Part 1 checks deliberately split GNU invocations
without metadata and retain a Tab diagnostic; those are not corrected-runtime
failures. `-c`, `-t`, `-p` and other GNU modes are unsupported.
Sanitizers may require a native environment without ptrace restrictions; an
environment failure is BLOCKED, not a pass. TSan is not an acceptance gate here.

## Tab-state correctness fix

A concrete reproducer is `tests/tab_context.txt`: an earlier tab followed by
space-only indentation. GNU retains tab-output state across paragraphs; resetting
TLS `tabs=false` lost it. `format_task()` now initializes from `tabs_before`.
There is also a lookahead dependency:

```text
        first paragraph
<TAB><TAB>next paragraph
```

GNU consumes the next indentation before emitting the previous paragraph.
The parser records only that leading space/tab prefix as `tabs_in_lookahead`;
the formatter applies it after its final input read, before final paragraph
output. Applying it at task entry would incorrectly affect early flushes in
long paragraphs. Both fields are initialized for every task; TLS is reset from
metadata on every invocation. Scheduling, batching and line breaking are unchanged.
The implementation is in [parser.c](parser.c), [parser.h](parser.h), and
[formatter.c](formatter.c). [tests/test_tab_state.py](tests/test_tab_state.py)
checks history, lookahead, long-buffer flushes, repeated tasks, EOF and seeded
mixed-whitespace inputs against GNU fmt. Passing these tests is not proof of
full GNU compatibility.

## Smoke, formal comparison and figures

```sh
./collect_environment.sh > /tmp/fmt-environment.json
./run_smoke_test.sh
./run_benchmarks.sh --help
./run_benchmarks.sh --profile full --workers 1,2,4,8,16 --repeats 10 --size-mib 100
```

Smoke uses deterministic small inputs and is labeled SMOKE. The formal wrapper
runs `benchmarks/run_external_eval.py` without duplicating its logic. Profiles
are `smoke` (1MiB, two repeats by default), `quick` (16MiB, three), and `full`
(100MiB, ten); the standalone smoke command uses one timed repeat. The default
worker sweep respects available affinity/quota; explicit W16 permits labeled
oversubscription. W means workers plus main for Pthreads, maximum jobs for GP.

Options include `--workers 4,8`, `--repeats`, `--size-mib`, `--aux-size-mib`,
`--seed` (configuration-order seed), `--pilot-repeats`, `--output`, `--fmt`,
`--parallel`, `--time`, `--cc`, `--external-only`, `--plan-only` and
`--sections overall partition tuning`, or the focused `partition-matched`
section with `--tuning-from` a previously frozen pilot JSON. A full run also
interleaves G, default/tuned GP and F/A in a post-pilot partition phase.
Workload seeds are fixed: seed42 for primary/pilot and seed43 for
held-out/partition inputs. Default output is a
unique directory in `benchmarks/runs/`; an existing output directory is rejected.
Missing requested dependencies produce explicit BLOCKED/nonzero status.

Each campaign freezes current source, rebuilt binaries, the pinned original
Pthreads source, tool identities, actual input bytes/hashes, commands, settings,
correctness, raw timings, summaries, diagnostics and GP joblogs. No previous
experiment directory or Git history is required to rebuild the original source.
Only byte-correct successful samples enter summaries. Timed stdout goes to
`/dev/null`; warnings and failures remain in logs. Correctness hashing, warmup,
and instrumentation are outside timed runs. GP CPU/tree memory are omitted
because their measurement scope has not been validated.

Verified real GNU Parallel commands (replace `input.txt` with your input):

```sh
LC_ALL=C fmt -w 80 < input.txt > /tmp/gnu.out
LC_ALL=C parallel --will-cite --pipe -k -j 4 --recend '\n\n' --block 1M \
  --joblog /tmp/gp-pipe.tsv 'fmt -w 80' < input.txt > /tmp/gp-pipe.out
LC_ALL=C parallel --will-cite --pipepart -a input.txt -k -j 4 \
  --recend '\n\n' --block 1M --joblog /tmp/gp-file.tsv 'fmt -w 80' > /tmp/gp-file.out
cmp /tmp/gnu.out /tmp/gp-pipe.out
cmp /tmp/gnu.out /tmp/gp-file.out
```

On the tested GNU Parallel version, shell `\n\n` and Python's two literal
newline characters both select blank-line record ends. `--block` is a target;
records can enlarge it. Job counts and observed start/runtime overlap are
separate from CPU utilization. Indentation boundaries without blank lines can
leave much less GP work, but other justified generic record rules may differ.

For a completed campaign DIRECTORY:

```sh
python3 benchmarks/audit_external_eval.py DIRECTORY
python3 benchmarks/plot_external_eval.py DIRECTORY
```

The runner writes `planned.csv`, `correctness.csv`, `raw.csv`, `summary.csv`,
`diagnostics.csv`, `input_manifest.json`, `metadata.json`, `gp_tuning.json`,
`commands.log`, and `gp_jobs/`. Figures and their source CSVs are in `plots/`:
PNG at 240dpi, PDF, SVG and `figure_captions.md`. The legacy
`run_thread_scaling.py`/`plot_thread_scaling.py` tools remain available;
`run_final_eval.py` is the historical pre-fix campaign workflow and still
references its historical datasets. Use the new wrapper for clean reproduction.

## Development scripts and changes

| File | Responsibility |
| --- | --- |
| `setup.sh` | Check dependencies; support explicitly requested apt installation. |
| `collect_environment.sh` | Capture tool versions, topology, affinity, limits, and build context. |
| `run_tests.sh` | Run regressions and fault injection, with an optional additional sanitizer pass. |
| `run_smoke_test.sh` | Build and run a small deterministic comparison with byte checks and figures. |
| `run_benchmarks.sh` | Forward validated CLI settings to the external comparison runner. |
| `benchmarks/run_external_eval.py` | Freeze sources/tools/inputs, check outputs, run interleaved measurements, and select pilot blocks. |
| `benchmarks/audit_external_eval.py` | Verify hashes, sample eligibility, repeats, diagnostics, and real GP joblogs. |
| `benchmarks/plot_external_eval.py` | Export figures, captions, and underlying CSV data. |
| `benchmarks/check_gp_records.py` | Check actual GP record splitting and cross-record formatting state. |
| `benchmarks/baselines/original/` | Supply pinned original Pthreads source and its hash manifest for offline rebuilding. |

This milestone fixes cross-task Tab history and indentation lookahead, adds
strict whitespace regressions, makes compiler flags configurable, includes a
verified original-source snapshot, and adds portable setup/test/smoke/benchmark/
environment wrappers with a fresh external-baseline runner and audit/plot tools.
No new scheduling algorithm or independent Writer thread was introduced.
