# Fuzzing (ROADMAP C-16)

Property tests use [bolero](https://github.com/camshaft/bolero) and live with the contract's
other tests in `contracts/pact/src/test/fuzz.rs`, where they can reach the test fixture and the
crate-internal hashing used to sign attestations.

| Target | Property |
|---|---|
| `fuzz_amounts_always_sum_to_cap` | Random caps, verdict amounts, settle amounts and paths always end with `paid + returned == cap`, an empty escrow and no lost tokens (invariant 2). |
| `fuzz_verdict_requires_valid_signature` | Random signatures, and valid signatures over a changed attestation, never record a verdict. |
| `fuzz_deadlines_never_trap` | Random deadlines and ledger jumps never trap: every call returns a value or a contract error. |
| `fuzz_metered_amounts_sum_to_cap` | Random caps, unit prices and voucher units: `close_meter` pays `units × unit_price` and returns the rest with an empty escrow, or rejects an over-cap product without moving funds. |
| `fuzz_usage_voucher_binds_pact_key_and_units` | A usage voucher with a random or corrupted signature, another pact's voucher, a different (including decreasing) unit count or a foreign meter key never settles; the untouched voucher still does. |
| `fuzz_delivery_empty_body` | Delivery digests bind both `pact_id` and exact body bytes, including empty bodies (`[]`). |

## Seed corpus layout (`fuzz/corpus/`)

Deterministic regression seeds live under `fuzz/corpus/<target>/*.seed` as small ASCII
`key=value` files (<4 KiB total, zero executable binaries). They cover known boundary conditions
so both `cargo test` regression checks and coverage-guided fuzzers start from edge cases:

- `fuzz/corpus/fuzz_amounts_always_sum_to_cap/`: `zero_amount.seed`, `exact_cap.seed`, `cap_plus_one.seed`, `deny_zero.seed`, `silence_release.seed`
- `fuzz/corpus/fuzz_verdict_requires_valid_signature/`: `zero_sig_amount_tweak.seed`, `ones_sig_envelope_tweak.seed`, `verdict_flip.seed`, `issued_ledger_boundary.seed`
- `fuzz/corpus/fuzz_metered_amounts_sum_to_cap/`: `zero_units.seed`, `exact_cap.seed`, `cap_plus_one.seed`, `unit_cap.seed`
- `fuzz/corpus/fuzz_usage_voucher_binds_pact_key_and_units/`: `zero_sig_zero_units.seed`, `max_units_last_byte.seed`
- `fuzz/corpus/fuzz_deadlines_never_trap/`: `exact_deadlines_zero_jump.seed`, `raw_zero_deadlines.seed`, `raw_inverted_deadlines.seed`, `max_u32_deadlines.seed`, `settle_horizon_jump.seed`
- `fuzz/corpus/fuzz_delivery_empty_body/`: `empty_body.seed`, `single_zero_byte.seed`, `empty_json_object.seed`

Regenerate the seed corpus deterministically (idempotent):

```bash
bash scripts/seed_fuzz_corpus.sh
```

`fuzz_corpus_regression` in `contracts/pact/src/test/fuzz.rs` replays every `.seed` file in
`fuzz/corpus/<target>/` against its property check, and `fuzz_corpus_negative_invalid_inputs_fail_closed`
verifies that malformed seeds and invalid boundary inputs fail closed.

## Running

```bash
bash scripts/seed_fuzz_corpus.sh
cargo test --locked -p pactwright-pact fuzz   # bounded bolero + corpus regression + negative tests
cargo install cargo-bolero                    # longer, coverage-guided runs
cargo bolero test --package pactwright-pact test::fuzz::fuzz_amounts_always_sum_to_cap
```
