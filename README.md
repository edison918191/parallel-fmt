# Parallel fmt

A Linux Pthreads implementation of default-mode paragraph formatting, based on
GNU Coreutils line-breaking logic. The main thread parses paragraph-aware tasks,
dispatches batches to workers, and writes results in input order. The default
streaming parser overlaps input preparation with formatting and accepts pipes
without spooling. `--pipeline eager` retains the full-parse path.

## Quick start

```sh
./setup.sh
make
# Optional -O3 executable: make performance
./parallel_fmt -j 4 -w 80 --batch fixed --batch-size 32 tests/input.txt
./run_tests.sh
./run_smoke_test.sh
./run_benchmarks.sh --help
```

The default setup command only checks dependencies. Ubuntu/Debian installation
commands are printed if something is missing; `./setup.sh --install` explicitly
requests apt installation. Compiling the C programs needs only a compiler, Make,
and libc/Pthreads. Python 3.8+, GNU fmt/timeout, GNU time and actual GNU Parallel
are used by the full test/benchmark workflow. Matplotlib is needed for figures.

Optional plotting environment:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Activate this environment before running plotting/smoke commands.
. .venv/bin/activate
```

Validated on Ubuntu 20.04 x86_64; other Linux systems are candidates for validation.
This implements the common default formatting mode, not every GNU fmt option.
See [Part 3](README_Part3.md) for exact policies, commands, limitations and tools.

- [Part 1: parser regression](README_Part1.md)
- [Part 2: Pthreads implementation](README_Part2.md)
- [Part 3: current architecture and reproducible workflow](README_Part3.md)
