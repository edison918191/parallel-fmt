#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
printf 'Invocation: python3 %q' "$root/benchmarks/run_external_eval.py"
printf ' %q' "$@"
printf '\n'
exec python3 "$root/benchmarks/run_external_eval.py" "$@"
