#!/usr/bin/env python3
"""Compare total end-to-end Soroban lifecycle costs from budget.toml."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import tomllib

REQUIRED_ENTRYPOINTS = ("open", "record_verdict", "settle", "release", "close_meter")
METRICS = ("instructions", "disk_read_bytes", "write_bytes")

LIFECYCLE_PATHS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("M2 happy path", ("open", "record_verdict", "settle")),
    ("M2 denied/release path", ("open", "record_verdict", "release")),
    ("M2 silence-pay path", ("open", "settle")),
    ("Metered close path", ("open", "close_meter")),
)


@dataclass(frozen=True)
class EntrypointCost:
    instructions: int
    disk_read_bytes: int
    write_bytes: int
    fee_stroops: int = 0


def is_strict_int(value: object) -> bool:
    """Return True for int values excluding bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def load_costs(
    budget_path: Path,
    bench_json_path: Path | None = None,
) -> dict[str, EntrypointCost]:
    """Load [tier_b] budgets from budget.toml and optional fee_charged from benchmark JSON."""
    data = tomllib.loads(budget_path.read_text(encoding="utf-8"))
    tier_b = data.get("tier_b")
    if not isinstance(tier_b, dict) or not tier_b:
        raise ValueError(f"Missing or empty [tier_b] in {budget_path}")

    fees_by_label: dict[str, int] = {}
    if bench_json_path is not None:
        bench_raw = json.loads(bench_json_path.read_text(encoding="utf-8"))
        rows = bench_raw.get("rows")
        if not isinstance(rows, list):
            raise ValueError(f"Benchmark JSON {bench_json_path} missing 'rows' list")
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("label"), str):
                fee = row.get("fee_charged", 0)
                if not is_strict_int(fee) or fee < 0:
                    raise ValueError(f"Invalid fee_charged for {row['label']}: {fee!r}")
                fees_by_label[row["label"]] = fee

    for required in REQUIRED_ENTRYPOINTS:
        if required not in tier_b:
            raise ValueError(f"Missing required entrypoint '{required}' in [tier_b] of {budget_path}")

    costs: dict[str, EntrypointCost] = {}
    for name, metrics in tier_b.items():
        if not isinstance(metrics, dict):
            raise ValueError(f"[tier_b.{name}] must be a table/inline-table")
        parsed: dict[str, int] = {}
        for metric in METRICS:
            if metric not in metrics:
                raise ValueError(f"[tier_b.{name}] missing metric '{metric}'")
            val = metrics[metric]
            if not is_strict_int(val) or val < 0:
                raise ValueError(f"Invalid {name}.{metric}: {val!r}")
            parsed[metric] = val

        fee_val = metrics.get("fee_stroops", fees_by_label.get(name, 0))
        if not is_strict_int(fee_val) or fee_val < 0:
            raise ValueError(f"Invalid fee_stroops for {name}: {fee_val!r}")

        costs[name] = EntrypointCost(
            instructions=parsed["instructions"],
            disk_read_bytes=parsed["disk_read_bytes"],
            write_bytes=parsed["write_bytes"],
            fee_stroops=fee_val,
        )

    return costs


def render_comparison(
    costs: dict[str, EntrypointCost],
    include_extend_ttl: bool = False,
) -> str:
    """Render deterministic Markdown comparison table for all lifecycle paths."""
    ttl_cost = costs.get("extend_pact_ttl", EntrypointCost(0, 0, 0, 0))

    lines = [
        "| Lifecycle path | Calls | CPU instructions | Disk read B | Write B | Fee (stroops) |",
        "|---|---|---:|---:|---:|---:|",
    ]

    for path_name, steps in LIFECYCLE_PATHS:
        call_names = list(steps)
        if include_extend_ttl:
            call_names.append("extend_pact_ttl")

        total_cpu = sum(costs[s].instructions for s in steps)
        total_read = sum(costs[s].disk_read_bytes for s in steps)
        total_write = sum(costs[s].write_bytes for s in steps)
        total_fee = sum(costs[s].fee_stroops for s in steps)

        if include_extend_ttl:
            total_cpu += ttl_cost.instructions
            total_read += ttl_cost.disk_read_bytes
            total_write += ttl_cost.write_bytes
            total_fee += ttl_cost.fee_stroops

        calls_str = " + ".join(f"`{c}`" for c in call_names)
        lines.append(
            f"| {path_name} | {calls_str} | {total_cpu:,} | {total_read:,} | {total_write:,} | {total_fee:,} |"
        )

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare total lifecycle costs from budget.toml.")
    parser.add_argument("--budget", type=Path, default=Path("budget.toml"), help="Path to budget.toml")
    parser.add_argument(
        "--bench-json",
        type=Path,
        default=Path("docs/benchmarks/2026-10-28-testnet.json"),
        help="Optional benchmark JSON for fee_charged stroops",
    )
    parser.add_argument(
        "--no-bench-json",
        action="store_true",
        help="Do not read benchmark JSON for fee stroops",
    )
    parser.add_argument(
        "--include-extend-ttl",
        action="store_true",
        help="Include optional extend_pact_ttl add-on in every lifecycle path",
    )
    args = parser.parse_args(argv)

    bench_path: Path | None = None if args.no_bench_json else args.bench_json
    if bench_path is not None and not bench_path.exists():
        print(f"ERROR: benchmark JSON not found: {bench_path}", file=sys.stderr)
        return 1

    try:
        costs = load_costs(args.budget, bench_path)
    except (OSError, ValueError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(render_comparison(costs, include_extend_ttl=args.include_extend_ttl))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
