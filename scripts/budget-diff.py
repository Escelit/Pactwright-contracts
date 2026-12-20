#!/usr/bin/env python3
"""Compare measured Soroban resource metrics JSON against budget.toml ceilings."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tomllib


def is_strict_int(value: object) -> bool:
    """Return True for int values excluding bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def load_budget(budget_path: Path) -> dict[str, dict[str, int]]:
    """Load [tier_b] entrypoint limits from budget.toml."""
    data = tomllib.loads(budget_path.read_text(encoding="utf-8"))
    tier_b = data.get("tier_b")
    if not isinstance(tier_b, dict) or not tier_b:
        raise ValueError(f"Missing or empty [tier_b] in {budget_path}")

    limits: dict[str, dict[str, int]] = {}
    for entrypoint, metrics in tier_b.items():
        if not isinstance(metrics, dict) or not metrics:
            raise ValueError(f"Invalid [tier_b.{entrypoint}] table in {budget_path}")
        parsed: dict[str, int] = {}
        for metric, val in metrics.items():
            if not is_strict_int(val) or val < 0:
                raise ValueError(f"Invalid ceiling for {entrypoint}.{metric}: {val!r}")
            parsed[metric] = val
        limits[entrypoint] = parsed
    return limits


def load_measured(measured_path: Path) -> dict[str, dict[str, int]]:
    """Load measured metrics from either {'rows': [...]} or {<entrypoint>: {...}} JSON."""
    raw = json.loads(measured_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Measured JSON root must be an object in {measured_path}")

    measured: dict[str, dict[str, int]] = {}
    if "rows" in raw:
        rows = raw["rows"]
        if not isinstance(rows, list):
            raise ValueError(f"'rows' must be a list in {measured_path}")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("label"), str):
                raise ValueError(f"Each row must be an object with string 'label' in {measured_path}")
            label = row["label"]
            if label in measured:
                raise ValueError(f"Duplicate measured entrypoint '{label}' in {measured_path}")
            measured[label] = row
    else:
        for label, row in raw.items():
            if not isinstance(row, dict):
                raise ValueError(f"Measured entry '{label}' must be an object in {measured_path}")
            measured[label] = row

    return measured


def format_delta(baseline: int, measured: int) -> str:
    """Format percentage delta without division-by-zero when baseline == 0."""
    if baseline == 0:
        return "0.00%" if measured == 0 else "N/A"
    pct = ((measured - baseline) / baseline) * 100.0
    return f"{pct:+.2f}%"


def classify_status(baseline: int, measured: int, warn_ratio: float) -> str:
    """Classify a single metric comparison as PASS, WARN, or FAIL."""
    if measured > baseline:
        return "FAIL"
    if baseline > 0 and measured >= baseline * warn_ratio:
        return "WARN"
    return "PASS"


def compare_budgets(
    limits: dict[str, dict[str, int]],
    measured: dict[str, dict[str, int]],
    warn_ratio: float = 0.95,
) -> tuple[str, bool]:
    """Build a Markdown diff table and return (markdown, passed)."""
    if not (0.0 < warn_ratio <= 1.0):
        raise ValueError(f"warn_ratio must be in (0, 1], got {warn_ratio}")

    lines = [
        "| Entrypoint | Metric | Baseline | Measured | % Delta | Status |",
        "|---|---|---:|---:|---:|---|",
    ]
    failed = False

    for entrypoint, metric_limits in limits.items():
        if entrypoint not in measured:
            raise ValueError(f"Missing entrypoint '{entrypoint}' in measured output")
        row = measured[entrypoint]

        for metric, baseline in metric_limits.items():
            if metric not in row:
                raise ValueError(f"Missing metric '{metric}' for entrypoint '{entrypoint}' in measured output")
            actual = row[metric]
            if not is_strict_int(actual) or actual < 0:
                raise ValueError(f"Invalid measured value for {entrypoint}.{metric}: {actual!r}")

            status = classify_status(baseline, actual, warn_ratio)
            if status == "FAIL":
                failed = True
            delta = format_delta(baseline, actual)
            lines.append(
                f"| `{entrypoint}` | `{metric}` | {baseline:,} | {actual:,} | {delta} | {status} |"
            )

    return "\n".join(lines), not failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diff measured metrics JSON against budget.toml.")
    parser.add_argument("--budget", type=Path, default=Path("budget.toml"), help="Path to budget.toml")
    parser.add_argument("--measured", type=Path, required=True, help="Path to measured metrics JSON")
    parser.add_argument(
        "--warn-ratio",
        type=float,
        default=0.95,
        help="Fraction of ceiling at or above which status becomes WARN (default: 0.95)",
    )
    args = parser.parse_args(argv)

    try:
        limits = load_budget(args.budget)
        measured = load_measured(args.measured)
        table, passed = compare_budgets(limits, measured, warn_ratio=args.warn_ratio)
    except (OSError, ValueError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(table)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
