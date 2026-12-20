#!/usr/bin/env python3
"""Validate budget.toml schema, entrypoint coverage against lib.rs, and 1.15x headroom."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sys
import tomllib

EXEMPT_ENTRYPOINTS = frozenset({
    "__constructor",
    "set_verifier",
    "get_pact",
    "get_config",
    "extend_pact_ttl",
})

POSITIVE_METRICS = ("instructions", "write_bytes")
NON_NEGATIVE_METRICS = ("disk_read_bytes",)
ALL_METRICS = POSITIVE_METRICS + NON_NEGATIVE_METRICS
HEADROOM_MULTIPLIER = Decimal("1.15")


def extract_entrypoints(lib_rs_path: Path) -> set[str]:
    """Extract all `pub fn` names from the `#[contractimpl]` block in lib.rs."""
    source = lib_rs_path.read_text(encoding="utf-8")
    impl_match = re.search(r"#\[contractimpl\]\s*impl\s+\w+\s*\{", source)
    if not impl_match:
        raise ValueError(f"No #[contractimpl] block found in {lib_rs_path}")

    body = source[impl_match.end():]
    entrypoints = set(re.findall(r"^\s*pub\s+fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", body, re.MULTILINE))
    if not entrypoints:
        raise ValueError(f"No public entrypoints found in {lib_rs_path}")
    return entrypoints


def is_strict_int(value: object) -> bool:
    """Return True for int values excluding bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def validate_budget_schema(
    budget_path: Path,
    lib_rs_path: Path,
    baseline_path: Path | None = None,
) -> list[str]:
    """Validate budget.toml against lib.rs entrypoints and optional baseline JSON.

    Returns a list of validation error strings (empty if valid).
    """
    errors: list[str] = []

    try:
        data = tomllib.loads(budget_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"Failed to load {budget_path}: {exc}"]

    for key in ("network", "source"):
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Top-level '{key}' must be a non-empty string")

    tier_b = data.get("tier_b")
    if not isinstance(tier_b, dict) or not tier_b:
        errors.append("Missing or empty [tier_b] table in budget.toml")
        return errors

    try:
        all_entrypoints = extract_entrypoints(lib_rs_path)
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
        return errors

    expected_budgeted = all_entrypoints - EXEMPT_ENTRYPOINTS
    configured = set(tier_b.keys())

    missing = sorted(expected_budgeted - configured)
    if missing:
        errors.append(f"Missing budgeted entrypoint(s) in [tier_b]: {', '.join(missing)}")

    unknown = sorted(configured - all_entrypoints)
    if unknown:
        errors.append(f"Unknown entrypoint(s) in [tier_b] not exported in lib.rs: {', '.join(unknown)}")

    for name, limits in tier_b.items():
        if not isinstance(limits, dict):
            errors.append(f"[tier_b.{name}] must be a table/inline-table")
            continue

        for metric in POSITIVE_METRICS:
            if metric not in limits:
                errors.append(f"[tier_b.{name}] missing required metric '{metric}'")
                continue
            val = limits[metric]
            if not is_strict_int(val) or val <= 0:
                errors.append(f"[tier_b.{name}].{metric} must be a positive integer (> 0), got {val!r}")

        for metric in NON_NEGATIVE_METRICS:
            if metric not in limits:
                errors.append(f"[tier_b.{name}] missing required metric '{metric}'")
                continue
            val = limits[metric]
            if not is_strict_int(val) or val < 0:
                errors.append(f"[tier_b.{name}].{metric} must be a non-negative integer (>= 0), got {val!r}")

    if baseline_path is not None:
        try:
            baseline_data = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Failed to load baseline JSON {baseline_path}: {exc}")
            return errors

        rows = baseline_data.get("rows")
        if not isinstance(rows, list):
            errors.append(f"Baseline JSON {baseline_path} missing 'rows' list")
            return errors

        measured_by_label = {row["label"]: row for row in rows if isinstance(row, dict) and "label" in row}
        for name, limits in tier_b.items():
            if not isinstance(limits, dict) or name not in measured_by_label:
                continue
            row = measured_by_label[name]
            for metric in ALL_METRICS:
                if metric not in limits or metric not in row:
                    continue
                limit_val = limits[metric]
                measured_val = row[metric]
                if not is_strict_int(limit_val) or not is_strict_int(measured_val):
                    continue
                min_required = math.ceil(Decimal(measured_val) * HEADROOM_MULTIPLIER)
                if limit_val < min_required:
                    errors.append(
                        f"[tier_b.{name}].{metric}={limit_val} is below 1.15x headroom "
                        f"(measured={measured_val}, minimum={min_required})"
                    )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate budget.toml schema and headroom.")
    parser.add_argument("--budget", type=Path, default=Path("budget.toml"), help="Path to budget.toml")
    parser.add_argument(
        "--lib",
        type=Path,
        default=Path("contracts/pact/src/lib.rs"),
        help="Path to contracts/pact/src/lib.rs",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path("docs/benchmarks/2026-10-28-testnet.json"),
        help="Path to baseline benchmark JSON for 1.15x headroom check",
    )
    parser.add_argument(
        "--no-baseline",
        action="store_true",
        help="Skip 1.15x headroom check against baseline JSON",
    )
    args = parser.parse_args(argv)

    baseline_path: Path | None = None if args.no_baseline else args.baseline
    if baseline_path is not None and not baseline_path.exists():
        print(f"ERROR: baseline file not found: {baseline_path}", file=sys.stderr)
        return 1

    errors = validate_budget_schema(args.budget, args.lib, baseline_path)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"OK: {args.budget} schema and headroom checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
