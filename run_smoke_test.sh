#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
make -C "$root"
# Runner builds frozen contenders independently and refuses existing output paths.
# --sections can be overridden explicitly by the caller.
exec python3 "$root/benchmarks/smoke_external.py" "$@"
