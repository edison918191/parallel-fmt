#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"
export LC_ALL=C
[[ $# == 0 || ( $# == 1 && "$1" == --sanitizers ) ]] || { echo 'Usage: ./run_tests.sh [--sanitizers]' >&2; exit 2; }
make test
python3 tests/test_phase2.py
python3 tests/test_final_eval.py
python3 tests/test_external_eval.py
make test-faults
if [[ "${1:-}" == --sanitizers ]]; then
  dir=$(mktemp -d)
  trap 'rm -rf -- "$dir"' EXIT
  "${CC:-cc}" -std=c11 -D_POSIX_C_SOURCE=200809L -g -O1 -pthread -fsanitize=address,undefined -fno-omit-frame-pointer -no-pie parallel_fmt.c scheduler.c writer.c metrics.c parser.c formatter.c -o "$dir/fmt"
  ASAN_OPTIONS=halt_on_error=1:detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 python3 tests/test_tab_state.py --binary "$dir/fmt" --quick
fi
