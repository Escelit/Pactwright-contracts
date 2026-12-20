//! Bolero property tests (ROADMAP C-16) and deterministic seed-corpus regression runner.
//! They run under `cargo test` with a bounded number of iterations; see `fuzz/README.md` for
//! seed corpus layout and longer runs with `cargo bolero test`.

use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    string::String,
    vec::Vec,
};

use ed25519_dalek::{Signature, Signer};
use soroban_sdk::{Bytes, BytesN};

use super::*;
use crate::{storage::GRACE_LEDGERS, Error, PactState, Verdict};

const ITERATIONS: usize = 200;
/// Keeps ledger jumps inside the TTL of every entry the test env created.
const MAX_JUMP: u32 = 20_000;

fn sign_usage_with(f: &Fixture, key: &SigningKey, pact_id: &BytesN<32>, units: u32) -> BytesN<64> {
    let voucher = crate::UsageVoucher {
        pact_id: pact_id.clone(),
        units,
    };
    let digest = hashing::usage_message(&f.env, &voucher);
    BytesN::from_array(&f.env, &key.sign(&digest.to_array()).to_bytes())
}

fn check_amounts_always_sum_to_cap(
    cap_raw: u64,
    amount_raw: u64,
    actual_raw: u64,
    wild_actual: i64,
    deny: bool,
    settle: bool,
) {
    let f = Fixture::new();
    let cap = 1 + (cap_raw % FUNDS as u64) as i128;
    let mut params = f.params(1);
    params.cap = cap;
    let pact_id = f.pact.open(&params);

    if deny {
        f.verdict(&pact_id, Verdict::Deny, 0);
        f.pact.release(&pact_id);
    } else {
        let amount = 1 + (amount_raw % cap as u64) as i128;
        f.verdict(&pact_id, Verdict::Allow, amount);
        // An arbitrary amount either settles legitimately or is rejected.
        let _ = f.pact.try_settle(&pact_id, &(wild_actual as i128));
        if f.pact.get_pact(&pact_id).state != PactState::Settled {
            if settle {
                let actual = 1 + (actual_raw % amount as u64) as i128;
                f.pact.settle(&pact_id, &actual);
            } else {
                f.advance_to(params.settle_deadline + 1);
                f.pact.release(&pact_id);
            }
        }
    }

    let pact = f.pact.get_pact(&pact_id);
    assert!(pact.state.is_terminal());
    assert_eq!(pact.paid_to_seller + pact.returned_to_buyer, cap);
    assert!(pact.paid_to_seller <= pact.allowed_amount || deny);
    assert_eq!(f.escrow_balance(), 0);
    assert_eq!(f.balance(&f.buyer) + f.balance(&f.seller), FUNDS);
}

fn check_verdict_requires_valid_signature(
    sig_lo: [u8; 32],
    sig_hi: [u8; 32],
    field: u8,
    tweak: u64,
) {
    let f = Fixture::new();
    let pact_id = f.open(1);
    let attestation = f.attestation(&pact_id, Verdict::Allow, CAP);

    // Random signature.
    let mut random = [0u8; 64];
    random[..32].copy_from_slice(&sig_lo);
    random[32..].copy_from_slice(&sig_hi);
    let random = BytesN::from_array(&f.env, &random);
    assert!(f
        .pact
        .try_record_verdict(&pact_id, &attestation, &random)
        .is_err());

    // Valid signature, one field changed afterwards.
    let signature = f.sign(&attestation);
    let mut changed = attestation.clone();
    match field % 4 {
        0 => changed.amount = 1 + (tweak % CAP as u64) as i128,
        1 => {
            let mut h = changed.envelope_hash.to_array();
            h[(tweak % 32) as usize] ^= 1 + (tweak % 255) as u8;
            changed.envelope_hash = BytesN::from_array(&f.env, &h);
        }
        2 => changed.verdict = Verdict::Deny,
        _ => changed.issued_ledger = START_LEDGER - 1 - (tweak % 100) as u32,
    }
    if changed != attestation {
        assert!(f
            .pact
            .try_record_verdict(&pact_id, &changed, &signature)
            .is_err());
    }
    assert_eq!(f.pact.get_pact(&pact_id).state, PactState::Funded);
}

fn check_metered_amounts_sum_to_cap(cap_raw: u64, price_raw: u64, units_raw: u64) {
    let f = Fixture::new();
    let cap = 1 + (cap_raw % FUNDS as u64) as i128;
    let unit_price = 1 + (price_raw % cap as u64) as i128;
    let units = (units_raw % (cap as u64 + 1)) as u32;
    let mut params = f.metered_params(1);
    params.cap = cap;
    if let Metering::Units(terms) = &mut params.meter {
        terms.unit_price = unit_price;
    }
    let pact_id = f.pact.open(&params);

    let product = i128::from(units) * unit_price;
    if product <= cap {
        f.pact
            .close_meter(&pact_id, &units, &f.sign_usage(&pact_id, units));
        let pact = f.pact.get_pact(&pact_id);
        assert_eq!(pact.state, PactState::Settled);
        assert_eq!(pact.paid_to_seller, product);
        assert_eq!(pact.returned_to_buyer, cap - product);
        assert_eq!(pact.paid_to_seller + pact.returned_to_buyer, cap);
        assert_eq!(f.balance(&f.seller), product);
        assert_eq!(f.balance(&f.buyer), FUNDS - product);
        assert_eq!(f.escrow_balance(), 0);
    } else {
        assert_eq!(
            f.pact
                .try_close_meter(&pact_id, &units, &f.sign_usage(&pact_id, units)),
            Err(Ok(Error::InvalidAmount))
        );
        let pact = f.pact.get_pact(&pact_id);
        assert_eq!(pact.state, PactState::Funded);
        assert_eq!(pact.paid_to_seller, 0);
        assert_eq!(pact.returned_to_buyer, 0);
        assert_eq!(f.balance(&f.seller), 0);
        assert_eq!(f.balance(&f.buyer), FUNDS - cap);
        assert_eq!(f.escrow_balance(), cap);
    }
    assert_eq!(
        f.balance(&f.buyer) + f.balance(&f.seller) + f.escrow_balance(),
        FUNDS
    );
}

fn check_usage_voucher_binds_pact_key_and_units(
    sig_lo: [u8; 32],
    signed_raw: u32,
    other_raw: u32,
    byte_idx: u8,
    key_seed: u8,
) {
    let f = Fixture::new();
    let unit_price = 1_000i128;
    let max_units = (CAP / unit_price) as u32;
    let signed_units = signed_raw % (max_units + 1);
    let other_units = (signed_units + 1 + other_raw % max_units) % (max_units + 1);

    let pact_id = f.pact.open(&f.metered_params(1));
    let other_pact = f.pact.open(&f.metered_params(2));
    let signature = f.sign_usage(&pact_id, signed_units);

    let mut random = [0u8; 64];
    random[..32].copy_from_slice(&sig_lo);
    random[32..].copy_from_slice(&sig_lo);
    let random = BytesN::from_array(&f.env, &random);
    assert!(f
        .pact
        .try_close_meter(&pact_id, &signed_units, &random)
        .is_err());

    let mut flipped = signature.to_array();
    flipped[(byte_idx % 64) as usize] ^= 0x01;
    let flipped = BytesN::from_array(&f.env, &flipped);
    assert!(f
        .pact
        .try_close_meter(&pact_id, &signed_units, &flipped)
        .is_err());

    assert!(f
        .pact
        .try_close_meter(&pact_id, &other_units, &signature)
        .is_err());
    if signed_units > 0 {
        assert!(f
            .pact
            .try_close_meter(&pact_id, &(signed_units - 1), &signature)
            .is_err());
    }
    assert!(f
        .pact
        .try_close_meter(&other_pact, &signed_units, &signature)
        .is_err());

    let foreign_key = signing_key(1 + key_seed % 8);
    let foreign = sign_usage_with(&f, &foreign_key, &pact_id, signed_units);
    assert!(f
        .pact
        .try_close_meter(&pact_id, &signed_units, &foreign)
        .is_err());

    for id in [&pact_id, &other_pact] {
        let pact = f.pact.get_pact(id);
        assert_eq!(pact.state, PactState::Funded);
        assert_eq!(pact.paid_to_seller, 0);
    }
    assert_eq!(f.balance(&f.seller), 0);
    assert_eq!(f.escrow_balance(), 2 * CAP);

    f.pact.close_meter(&pact_id, &signed_units, &signature);
    let pact = f.pact.get_pact(&pact_id);
    let product = i128::from(signed_units) * unit_price;
    assert_eq!(pact.state, PactState::Settled);
    assert_eq!(pact.paid_to_seller, product);
    assert_eq!(pact.returned_to_buyer, CAP - product);
    assert_eq!(f.balance(&f.seller), product);
    assert_eq!(f.escrow_balance(), CAP);
    assert_eq!(f.pact.get_pact(&other_pact).state, PactState::Funded);
    assert_eq!(
        f.balance(&f.buyer) + f.balance(&f.seller) + f.escrow_balance(),
        FUNDS
    );
}

fn check_deadlines_never_trap(verdict_raw: u32, settle_raw: u32, jump: u32, raw: bool) {
    let f = Fixture::new();
    let now = f.now();
    let mut params = f.params(1);
    if raw {
        params.verdict_deadline = verdict_raw;
        params.settle_deadline = settle_raw;
    } else {
        params.verdict_deadline = now.saturating_add(1 + verdict_raw % MAX_JUMP);
        params.settle_deadline = params
            .verdict_deadline
            .saturating_add(settle_raw % MAX_JUMP);
    }

    let opened = f.pact.try_open(&params);
    assert!(!matches!(opened, Err(Err(_))), "open trapped: {:?}", opened);
    let Ok(Ok(pact_id)) = opened else {
        assert_eq!(opened, Err(Ok(Error::BadDeadlines)));
        return;
    };

    let pact = f.pact.get_pact(&pact_id);
    let horizon = (pact.settle_deadline - now + GRACE_LEDGERS - 1).min(MAX_JUMP);
    f.advance_to(now + jump % (horizon + 1));

    let settled = f.pact.try_settle(&pact_id, &CAP);
    assert!(!matches!(settled, Err(Err(_))), "settle trapped");
    let released = f.pact.try_release(&pact_id);
    assert!(!matches!(released, Err(Err(_))), "release trapped");
    let extended = f.pact.try_extend_pact_ttl(&pact_id);
    assert!(!matches!(extended, Err(Err(_))), "extend trapped");
}

fn check_delivery_empty_body(body: &[u8]) {
    let f = Fixture::new();
    let pact_a = f.open(1);
    let pact_b = f.open(2);
    let body_hash = f
        .env
        .crypto()
        .sha256(&Bytes::from_slice(&f.env, body))
        .to_bytes();
    let msg_a = hashing::delivery_message(&f.env, &pact_a, &body_hash);
    let msg_b = hashing::delivery_message(&f.env, &pact_b, &body_hash);
    assert_ne!(msg_a, msg_b);

    let seller_key = signing_key(9);
    let sig: Signature = seller_key.sign(&msg_a.to_array());
    assert!(seller_key
        .verifying_key()
        .verify_strict(&msg_a.to_array(), &sig)
        .is_ok());
    assert!(seller_key
        .verifying_key()
        .verify_strict(&msg_b.to_array(), &sig)
        .is_err());

    let mut mutated = body.to_vec();
    mutated.push(0x00);
    let mutated_hash = f
        .env
        .crypto()
        .sha256(&Bytes::from_slice(&f.env, &mutated))
        .to_bytes();
    let mutated_msg = hashing::delivery_message(&f.env, &pact_a, &mutated_hash);
    assert!(seller_key
        .verifying_key()
        .verify_strict(&mutated_msg.to_array(), &sig)
        .is_err());
}

/// Invariant 2 under random amounts and paths: at the terminal state
/// `paid_to_seller + returned_to_buyer == cap`, the escrow is empty and no token is lost.
#[test]
fn fuzz_amounts_always_sum_to_cap() {
    bolero::check!()
        .with_type::<(u64, u64, u64, i64, bool, bool)>()
        .with_iterations(ITERATIONS)
        .for_each(
            |&(cap_raw, amount_raw, actual_raw, wild_actual, deny, settle)| {
                check_amounts_always_sum_to_cap(
                    cap_raw,
                    amount_raw,
                    actual_raw,
                    wild_actual,
                    deny,
                    settle,
                );
            },
        );
}

/// A verdict is never recorded without the verifier's signature over the exact attestation.
#[test]
fn fuzz_verdict_requires_valid_signature() {
    bolero::check!()
        .with_type::<([u8; 32], [u8; 32], u8, u64)>()
        .with_iterations(ITERATIONS)
        .for_each(|&(sig_lo, sig_hi, field, tweak)| {
            check_verdict_requires_valid_signature(sig_lo, sig_hi, field, tweak);
        });
}

/// Metered invariant 2: a successful `close_meter` pays `units × unit_price` to the seller and
/// returns the rest to the buyer, while an over-cap product is rejected without moving funds.
#[test]
fn fuzz_metered_amounts_sum_to_cap() {
    bolero::check!()
        .with_type::<(u64, u64, u64)>()
        .with_iterations(ITERATIONS)
        .for_each(|&(cap_raw, price_raw, units_raw)| {
            check_metered_amounts_sum_to_cap(cap_raw, price_raw, units_raw);
        });
}

/// A usage voucher only settles the pact, unit count and meter key it was signed for: random or
/// corrupted signatures, another pact's voucher, a different unit count (including a decreasing
/// one) and a foreign key never settle; the untouched voucher still does.
#[test]
fn fuzz_usage_voucher_binds_pact_key_and_units() {
    bolero::check!()
        .with_type::<([u8; 32], u32, u32, u8, u8)>()
        .with_iterations(ITERATIONS)
        .for_each(|&(sig_lo, signed_raw, other_raw, byte_idx, key_seed)| {
            check_usage_voucher_binds_pact_key_and_units(
                sig_lo, signed_raw, other_raw, byte_idx, key_seed,
            );
        });
}

/// Deadline arithmetic never traps: every call returns a value or a contract error.
#[test]
fn fuzz_deadlines_never_trap() {
    bolero::check!()
        .with_type::<(u32, u32, u32, bool)>()
        .with_iterations(ITERATIONS)
        .for_each(|&(verdict_raw, settle_raw, jump, raw)| {
            check_deadlines_never_trap(verdict_raw, settle_raw, jump, raw);
        });
}

/// Delivery digests bind both `pact_id` and exact body bytes, including empty bodies.
#[test]
fn fuzz_delivery_empty_body() {
    bolero::check!()
        .with_type::<Vec<u8>>()
        .with_iterations(ITERATIONS)
        .for_each(|body| {
            check_delivery_empty_body(body);
        });
}

// --- Seed corpus regression runner & negative tests ---

fn parse_seed_map(raw: &str) -> Result<BTreeMap<String, String>, String> {
    let mut map = BTreeMap::new();
    for (idx, line) in raw.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let Some((k, v)) = trimmed.split_once('=') else {
            return Err(std::format!("line {}: missing '='", idx + 1));
        };
        let key = k.trim();
        if key.is_empty() {
            return Err(std::format!("line {}: empty key", idx + 1));
        }
        if map
            .insert(String::from(key), String::from(v.trim()))
            .is_some()
        {
            return Err(std::format!("line {}: duplicate key '{}'", idx + 1, key));
        }
    }
    Ok(map)
}

fn req_field<'a>(map: &'a BTreeMap<String, String>, key: &str) -> Result<&'a str, String> {
    map.get(key)
        .map(String::as_str)
        .ok_or_else(|| std::format!("missing field '{}'", key))
}

fn parse_u64(map: &BTreeMap<String, String>, key: &str) -> Result<u64, String> {
    req_field(map, key)?
        .parse::<u64>()
        .map_err(|e| std::format!("invalid u64 '{}': {}", key, e))
}

fn parse_i64(map: &BTreeMap<String, String>, key: &str) -> Result<i64, String> {
    req_field(map, key)?
        .parse::<i64>()
        .map_err(|e| std::format!("invalid i64 '{}': {}", key, e))
}

fn parse_u32(map: &BTreeMap<String, String>, key: &str) -> Result<u32, String> {
    req_field(map, key)?
        .parse::<u32>()
        .map_err(|e| std::format!("invalid u32 '{}': {}", key, e))
}

fn parse_u8(map: &BTreeMap<String, String>, key: &str) -> Result<u8, String> {
    req_field(map, key)?
        .parse::<u8>()
        .map_err(|e| std::format!("invalid u8 '{}': {}", key, e))
}

fn parse_bool(map: &BTreeMap<String, String>, key: &str) -> Result<bool, String> {
    req_field(map, key)?
        .parse::<bool>()
        .map_err(|e| std::format!("invalid bool '{}': {}", key, e))
}

fn decode_hex_bytes(hex: &str) -> Result<Vec<u8>, String> {
    if !hex.len().is_multiple_of(2) {
        return Err(String::from("odd hex length"));
    }
    let bytes = hex.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() / 2);
    for pair in bytes.as_chunks::<2>().0 {
        let s = core::str::from_utf8(pair).map_err(|_| String::from("non-ascii hex"))?;
        let b = u8::from_str_radix(s, 16).map_err(|e| std::format!("bad hex byte: {}", e))?;
        out.push(b);
    }
    Ok(out)
}

fn parse_hex_32(map: &BTreeMap<String, String>, key: &str) -> Result<[u8; 32], String> {
    let raw = decode_hex_bytes(req_field(map, key)?)?;
    if raw.len() != 32 {
        return Err(std::format!(
            "field '{}' expected 32 bytes, got {}",
            key,
            raw.len()
        ));
    }
    let mut arr = [0u8; 32];
    arr.copy_from_slice(&raw);
    Ok(arr)
}

fn corpus_files(dir: &Path) -> Vec<PathBuf> {
    let mut files: Vec<PathBuf> = fs::read_dir(dir)
        .unwrap_or_else(|e| panic!("missing corpus dir {}: {}", dir.display(), e))
        .filter_map(|entry| {
            let path = entry.ok()?.path();
            if path.extension().and_then(|e| e.to_str()) == Some("seed") {
                Some(path)
            } else {
                None
            }
        })
        .collect();
    files.sort();
    assert!(
        !files.is_empty(),
        "corpus dir {} has no .seed files (run scripts/seed_fuzz_corpus.sh)",
        dir.display()
    );
    files
}

fn run_seed_file(target: &str, path: &Path) -> Result<(), String> {
    let raw = fs::read_to_string(path)
        .map_err(|e| std::format!("failed to read {}: {}", path.display(), e))?;
    let map = parse_seed_map(&raw)?;
    match target {
        "fuzz_amounts_always_sum_to_cap" => check_amounts_always_sum_to_cap(
            parse_u64(&map, "cap_raw")?,
            parse_u64(&map, "amount_raw")?,
            parse_u64(&map, "actual_raw")?,
            parse_i64(&map, "wild_actual")?,
            parse_bool(&map, "deny")?,
            parse_bool(&map, "settle")?,
        ),
        "fuzz_verdict_requires_valid_signature" => check_verdict_requires_valid_signature(
            parse_hex_32(&map, "sig_lo")?,
            parse_hex_32(&map, "sig_hi")?,
            parse_u8(&map, "field")?,
            parse_u64(&map, "tweak")?,
        ),
        "fuzz_metered_amounts_sum_to_cap" => check_metered_amounts_sum_to_cap(
            parse_u64(&map, "cap_raw")?,
            parse_u64(&map, "price_raw")?,
            parse_u64(&map, "units_raw")?,
        ),
        "fuzz_usage_voucher_binds_pact_key_and_units" => {
            check_usage_voucher_binds_pact_key_and_units(
                parse_hex_32(&map, "sig_lo")?,
                parse_u32(&map, "signed_raw")?,
                parse_u32(&map, "other_raw")?,
                parse_u8(&map, "byte_idx")?,
                parse_u8(&map, "key_seed")?,
            )
        }
        "fuzz_deadlines_never_trap" => check_deadlines_never_trap(
            parse_u32(&map, "verdict_raw")?,
            parse_u32(&map, "settle_raw")?,
            parse_u32(&map, "jump")?,
            parse_bool(&map, "raw")?,
        ),
        "fuzz_delivery_empty_body" => {
            let body = decode_hex_bytes(req_field(&map, "body_hex")?)?;
            check_delivery_empty_body(&body);
        }
        other => return Err(std::format!("unknown corpus target '{}'", other)),
    }
    Ok(())
}

/// Replays every committed regression seed in `fuzz/corpus/<target>/*.seed`.
#[test]
fn fuzz_corpus_regression() {
    let corpus_root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../fuzz/corpus");
    let targets = [
        "fuzz_amounts_always_sum_to_cap",
        "fuzz_verdict_requires_valid_signature",
        "fuzz_metered_amounts_sum_to_cap",
        "fuzz_usage_voucher_binds_pact_key_and_units",
        "fuzz_deadlines_never_trap",
        "fuzz_delivery_empty_body",
    ];

    for target in targets {
        let dir = corpus_root.join(target);
        for file in corpus_files(&dir) {
            run_seed_file(target, &file)
                .unwrap_or_else(|e| panic!("seed {} failed: {}", file.display(), e));
        }
    }
}

/// Negative / failure-mode tests proving malformed seeds and invalid boundary inputs fail closed.
#[test]
fn fuzz_corpus_negative_invalid_inputs_fail_closed() {
    // 1. Seed parser rejects malformed, truncated, duplicate, bad-hex and out-of-range inputs.
    assert!(parse_seed_map("not_a_key_value").is_err());
    assert!(parse_seed_map("=123").is_err());
    assert!(parse_seed_map("cap_raw=1\ncap_raw=2").is_err());
    let empty_map = parse_seed_map("").unwrap();
    assert!(parse_u64(&empty_map, "cap_raw").is_err());

    let bad_hex = parse_seed_map("sig_lo=abcd\nbody_hex=zz").unwrap();
    assert!(parse_hex_32(&bad_hex, "sig_lo").is_err());
    assert!(decode_hex_bytes(req_field(&bad_hex, "body_hex").unwrap()).is_err());
    assert!(decode_hex_bytes("abc").is_err());

    // 2. Contract entrypoints fail closed on zero, negative, cap+1 and bad-deadline boundaries.
    let f = Fixture::new();

    for bad_cap in [0i128, -1] {
        let mut p = f.params(10);
        p.cap = bad_cap;
        assert_eq!(f.pact.try_open(&p), Err(Ok(Error::InvalidAmount)));
    }

    for (verdict_d, settle_d) in [(f.now(), f.now() + 100), (f.now() + 200, f.now() + 100)] {
        let mut p = f.params(11);
        p.verdict_deadline = verdict_d;
        p.settle_deadline = settle_d;
        assert_eq!(f.pact.try_open(&p), Err(Ok(Error::BadDeadlines)));
    }

    let pact_id = f.open(12);
    for bad_amount in [0i128, CAP + 1] {
        let att = f.attestation(&pact_id, Verdict::Allow, bad_amount);
        let sig = f.sign(&att);
        assert_eq!(
            f.pact.try_record_verdict(&pact_id, &att, &sig),
            Err(Ok(Error::InvalidAmount))
        );
    }
    assert_eq!(f.pact.get_pact(&pact_id).state, PactState::Funded);

    f.verdict(&pact_id, Verdict::Allow, CAP - 1);
    for bad_actual in [0i128, CAP] {
        assert_eq!(
            f.pact.try_settle(&pact_id, &bad_actual),
            Err(Ok(Error::InvalidAmount))
        );
    }
    assert_eq!(f.pact.get_pact(&pact_id).state, PactState::Allowed);
    assert_eq!(f.escrow_balance(), CAP);

    let metered_id = f.pact.open(&f.metered_params(13));
    let over_cap_units = ((CAP / 1_000) + 1) as u32;
    assert_eq!(
        f.pact.try_close_meter(
            &metered_id,
            &over_cap_units,
            &f.sign_usage(&metered_id, over_cap_units)
        ),
        Err(Ok(Error::InvalidAmount))
    );
    assert_eq!(f.pact.get_pact(&metered_id).state, PactState::Funded);
}
