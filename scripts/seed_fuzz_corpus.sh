#!/usr/bin/env bash
# Deterministic seed corpus generator for Pactwright fuzz targets.
# Writes small ASCII boundary seeds under fuzz/corpus/<target>/ and is idempotent.
set -euo pipefail

cd "$(dirname "$0")/.."

CORPUS_ROOT="fuzz/corpus"

write_seed() {
  local target="$1"
  local name="$2"
  local dir="${CORPUS_ROOT}/${target}"
  mkdir -p "${dir}"
  cat > "${dir}/${name}.seed"
}

# 1. fuzz_amounts_always_sum_to_cap
write_seed "fuzz_amounts_always_sum_to_cap" "zero_amount" <<'EOF'
cap_raw=0
amount_raw=0
actual_raw=0
wild_actual=0
deny=false
settle=true
EOF

write_seed "fuzz_amounts_always_sum_to_cap" "exact_cap" <<'EOF'
cap_raw=9999999
amount_raw=9999999
actual_raw=9999999
wild_actual=10000000
deny=false
settle=true
EOF

write_seed "fuzz_amounts_always_sum_to_cap" "cap_plus_one" <<'EOF'
cap_raw=9999999
amount_raw=9999999
actual_raw=0
wild_actual=10000001
deny=false
settle=true
EOF

write_seed "fuzz_amounts_always_sum_to_cap" "deny_zero" <<'EOF'
cap_raw=9999999
amount_raw=0
actual_raw=0
wild_actual=-1
deny=true
settle=false
EOF

write_seed "fuzz_amounts_always_sum_to_cap" "silence_release" <<'EOF'
cap_raw=1000
amount_raw=500
actual_raw=0
wild_actual=0
deny=false
settle=false
EOF

# 2. fuzz_verdict_requires_valid_signature
write_seed "fuzz_verdict_requires_valid_signature" "zero_sig_amount_tweak" <<'EOF'
sig_lo=0000000000000000000000000000000000000000000000000000000000000000
sig_hi=0000000000000000000000000000000000000000000000000000000000000000
field=0
tweak=0
EOF

write_seed "fuzz_verdict_requires_valid_signature" "ones_sig_envelope_tweak" <<'EOF'
sig_lo=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
sig_hi=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
field=1
tweak=31
EOF

write_seed "fuzz_verdict_requires_valid_signature" "verdict_flip" <<'EOF'
sig_lo=0101010101010101010101010101010101010101010101010101010101010101
sig_hi=0202020202020202020202020202020202020202020202020202020202020202
field=2
tweak=1
EOF

write_seed "fuzz_verdict_requires_valid_signature" "issued_ledger_boundary" <<'EOF'
sig_lo=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
sig_hi=5555555555555555555555555555555555555555555555555555555555555555
field=3
tweak=0
EOF

# 3. fuzz_metered_amounts_sum_to_cap
write_seed "fuzz_metered_amounts_sum_to_cap" "zero_units" <<'EOF'
cap_raw=9999999
price_raw=999
units_raw=0
EOF

write_seed "fuzz_metered_amounts_sum_to_cap" "exact_cap" <<'EOF'
cap_raw=9999
price_raw=999
units_raw=10
EOF

write_seed "fuzz_metered_amounts_sum_to_cap" "cap_plus_one" <<'EOF'
cap_raw=9999
price_raw=999
units_raw=11
EOF

write_seed "fuzz_metered_amounts_sum_to_cap" "unit_cap" <<'EOF'
cap_raw=0
price_raw=0
units_raw=1
EOF

# 4. fuzz_usage_voucher_binds_pact_key_and_units
write_seed "fuzz_usage_voucher_binds_pact_key_and_units" "zero_sig_zero_units" <<'EOF'
sig_lo=0000000000000000000000000000000000000000000000000000000000000000
signed_raw=0
other_raw=0
byte_idx=0
key_seed=0
EOF

write_seed "fuzz_usage_voucher_binds_pact_key_and_units" "max_units_last_byte" <<'EOF'
sig_lo=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
signed_raw=10000
other_raw=1
byte_idx=63
key_seed=7
EOF

# 5. fuzz_deadlines_never_trap
write_seed "fuzz_deadlines_never_trap" "exact_deadlines_zero_jump" <<'EOF'
verdict_raw=0
settle_raw=0
jump=0
raw=false
EOF

write_seed "fuzz_deadlines_never_trap" "raw_zero_deadlines" <<'EOF'
verdict_raw=0
settle_raw=0
jump=0
raw=true
EOF

write_seed "fuzz_deadlines_never_trap" "raw_inverted_deadlines" <<'EOF'
verdict_raw=2000
settle_raw=1500
jump=0
raw=true
EOF

write_seed "fuzz_deadlines_never_trap" "max_u32_deadlines" <<'EOF'
verdict_raw=4294967295
settle_raw=4294967295
jump=4294967295
raw=true
EOF

write_seed "fuzz_deadlines_never_trap" "settle_horizon_jump" <<'EOF'
verdict_raw=119
settle_raw=600
jump=19999
raw=false
EOF

# 6. fuzz_delivery_empty_body
write_seed "fuzz_delivery_empty_body" "empty_body" <<'EOF'
body_hex=
EOF

write_seed "fuzz_delivery_empty_body" "single_zero_byte" <<'EOF'
body_hex=00
EOF

write_seed "fuzz_delivery_empty_body" "empty_json_object" <<'EOF'
body_hex=7b7d
EOF

total_bytes=$(find "${CORPUS_ROOT}" -type f -name '*.seed' -exec cat {} + | wc -c | tr -d ' ')
seed_count=$(find "${CORPUS_ROOT}" -type f -name '*.seed' | wc -l | tr -d ' ')

if [ "${total_bytes}" -ge 4096 ]; then
  echo "ERROR: seed corpus size (${total_bytes} bytes) exceeds 4096-byte budget" >&2
  exit 1
fi

echo "Seeded ${seed_count} corpus files (${total_bytes} bytes total) under ${CORPUS_ROOT}/"
