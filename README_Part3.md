# Part 3: Scheduler, ordered Writer, and batching

Part 3 separates scheduling and output handling from the Pthreads driver.
The parser still produces paragraph-aware byte ranges, and workers still format
each range separately using thread-local formatting state. Batching groups
adjacent tasks for dispatch; it preserves each task's boundaries and metadata.

This document describes the program and development tools. It contains no
benchmark measurements or evaluation conclusions.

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

The ring bounds outstanding batches, including completed batches awaiting
output. Its capacity is measured in batches, so it is not a fixed byte limit.
The complete parser task list is also retained in memory.

## Build and run

From the project root on Linux, use GCC, Make, and Pthreads:

```sh
make
./parallel_fmt -j 4 -w 40 tests/input.txt
./parallel_fmt -j 8 --batch fixed --batch-size 16 tests/input.txt
./parallel_fmt -j 8 --batch adaptive --target-bytes 16384 --queue-size 16 tests/input.txt
./parallel_fmt -j 4 --scheduler static --batch size tests/input.txt
cat tests/input.txt | ./parallel_fmt -j 2 -w 40
```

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

Queued work means submitted batches that workers have not claimed. High
occupancy starts at half the ring capacity, rounded up. Reduced caps and
budgets have a minimum of one. Byte-budget policies always accept at least one
task, including a task larger than the budget. The final batch may be smaller.

## Synchronization and ownership

Scheduler counters and completion publication are protected by a mutex.
Condition-variable waits recheck their predicates. Formatting and output writes
run outside the scheduler lock. When the ring is full, the main thread writes
and retires the oldest batch before preparing more work.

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
make test
make test-faults
```

`make test` covers parser context, formatting regression, deterministic batch
selection, ordered pipeline behavior, batching, and GNU compatibility checks.
`make test-faults` exercises failure handling with allocation/thread/I/O fault
injection and sanitizers. These tools require Python 3; fault tests also use
GCC sanitizer and linker-wrapper support.

`python3 tests/test_phase2.py` checks later scheduling and diagnostics features.
`python3 tests/test_final_eval.py` checks benchmark timeout handling, result
filtering, and resume behavior. Compatibility remains scoped to the implemented
formatting mode; cross-task tab/context cases retain known GNU differences.

The thread-scaling runner supports workers 1 through 16 and can produce plots:

```sh
python3 benchmarks/run_thread_scaling.py --no-plot --output benchmarks/thread_scaling/run1
python3 benchmarks/plot_thread_scaling.py benchmarks/thread_scaling/run1/summary.csv
```

Plotting requires Matplotlib. The runner can build the original project code
from Git or accept `--baseline PATH`; GNU `fmt` is a separate serial reference.
Use `--help` to select inputs, workloads, repetitions, or worker counts.

Other scripts in `benchmarks/` run batching experiments, inspect diagnostics,
validate evaluation data, or plot existing measurements. Final-evaluation
tools depend on historical snapshots and datasets referenced by those scripts.
Generated inputs, build snapshots, measurements, charts, and reports are
excluded from this source-only staging set.
