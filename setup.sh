#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
case "${1:-}" in
  --install)
    . /etc/os-release
    case "${ID:-}" in ubuntu|debian) ;; *) echo 'BLOCKED: --install supports Ubuntu/Debian only.' >&2; exit 2;; esac
    echo 'Explicit --install requested: installing apt build/test/benchmark dependencies.'
    sudo apt install build-essential python3 python3-venv coreutils time parallel
    shift;;
  --help) echo 'Usage: ./setup.sh [--install] [--build-only]'; echo 'Plotting (optional): python3 -m venv .venv; .venv/bin/pip install -r requirements.txt'; exit 0;;
esac
build_only=false
if [[ "${1:-}" == --build-only ]]; then build_only=true; shift; fi
[[ $# == 0 ]] || { echo 'Unknown setup option' >&2; exit 2; }
missing=0
commands=("${CC:-cc}" make)
if ! "$build_only"; then commands+=(python3 fmt timeout parallel /usr/bin/time); fi
for cmd in "${commands[@]}"; do
  if command -v "$cmd" >/dev/null 2>&1; then echo "OK: $cmd"; else echo "BLOCKED: missing $cmd"; missing=1; fi
done
if ! "$build_only" && command -v parallel >/dev/null 2>&1; then
  if ! parallel --version | head -1 | grep -q 'GNU parallel'; then echo 'BLOCKED: parallel is not GNU Parallel'; missing=1; fi
fi
if ! "$build_only"; then
  python3 -c 'import sys; assert sys.version_info >= (3,8)' || missing=1
  if python3 -c 'import matplotlib' 2>/dev/null; then echo 'OK: optional Matplotlib'; else echo 'OPTIONAL: plotting needs python3 -m venv .venv and .venv/bin/pip install -r requirements.txt'; fi
fi
if [[ $missing == 1 ]]; then
  echo 'Ubuntu/Debian guidance: sudo apt install build-essential python3 python3-venv coreutils time parallel'
  echo 'No packages were installed by the default check.'
  exit 2
fi
