#!/usr/bin/env bash
# Check that the built pact WASM exists, has a valid WASM magic header,
# and stays within the configurable byte ceiling (default: 60 KiB = 61440 B).
set -euo pipefail

cd "$(dirname "$0")/.."

WASM_PATH="${1:-${WASM_PATH:-target/wasm32v1-none/release/pactwright_pact.wasm}}"
MAX_BYTES="${2:-${WASM_MAX_BYTES:-61440}}"

if ! [[ "$MAX_BYTES" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: ceiling must be a positive integer in bytes, got: $MAX_BYTES" >&2
  exit 1
fi

if [ ! -f "$WASM_PATH" ]; then
  echo "ERROR: WASM file not found: $WASM_PATH" >&2
  echo "Hint: run scripts/build.sh to build the contract WASM first." >&2
  exit 1
fi

size_bytes="$(wc -c < "$WASM_PATH" | tr -d '[:space:]')"
if [ "$size_bytes" -lt 8 ]; then
  echo "ERROR: $WASM_PATH is too small ($size_bytes bytes) to be a valid WASM binary." >&2
  exit 1
fi

magic="$(od -An -tx1 -N4 "$WASM_PATH" | tr -d '[:space:]')"
if [ "$magic" != "0061736d" ]; then
  echo "ERROR: $WASM_PATH does not start with the WASM magic header (expected 0061736d, got $magic)." >&2
  exit 1
fi

headroom_bytes=$((MAX_BYTES - size_bytes))
headroom_pct="$(awk -v h="$headroom_bytes" -v m="$MAX_BYTES" 'BEGIN { printf "%.2f", (h / m) * 100 }')"

echo "WASM: $WASM_PATH"
echo "Size: $size_bytes B | Ceiling: $MAX_BYTES B | Headroom: $headroom_bytes B ($headroom_pct%)"

if [ "$size_bytes" -gt "$MAX_BYTES" ]; then
  echo "FAIL: WASM size ($size_bytes B) exceeds ceiling ($MAX_BYTES B)." >&2
  exit 1
fi

echo "OK: WASM size is within budget."
