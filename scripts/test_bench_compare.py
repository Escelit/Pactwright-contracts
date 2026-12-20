#!/usr/bin/env python3
"""Unit tests for scripts/bench-compare.py."""

import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_PATH = Path(__file__).resolve().parent / "bench-compare.py"
SPEC = importlib.util.spec_from_file_location("bench_compare", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules["bench_compare"] = MODULE
SPEC.loader.exec_module(MODULE)


SAMPLE_BUDGET = """
network = "testnet"
source = "pactwright-deployer"

[tier_b]
open            = { instructions = 1_000, disk_read_bytes = 100, write_bytes = 500 }
record_verdict  = { instructions = 2_000, disk_read_bytes = 0,   write_bytes = 300 }
settle          = { instructions = 1_500, disk_read_bytes = 200, write_bytes = 400 }
release         = { instructions = 1_200, disk_read_bytes = 150, write_bytes = 350 }
close_meter     = { instructions = 2_500, disk_read_bytes = 250, write_bytes = 600 }
"""

SAMPLE_BUDGET_WITH_TTL = SAMPLE_BUDGET + """
extend_pact_ttl = { instructions = 500,   disk_read_bytes = 50,  write_bytes = 100 }
"""


class BenchCompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.budget_path = self.root / "budget.toml"
        self.budget_path.write_text(SAMPLE_BUDGET, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_lifecycle_totals_and_deterministic_output(self) -> None:
        costs = MODULE.load_costs(self.budget_path)
        out1 = MODULE.render_comparison(costs, include_extend_ttl=False)
        out2 = MODULE.render_comparison(costs, include_extend_ttl=False)
        self.assertEqual(out1, out2)

        # M2 happy path: open(1000) + record_verdict(2000) + settle(1500) = 4,500 CPU
        self.assertIn("| M2 happy path | `open` + `record_verdict` + `settle` | 4,500 | 300 | 1,200 | 0 |", out1)
        # M2 denied/release path: 1000 + 2000 + 1200 = 4,200 CPU
        self.assertIn("| M2 denied/release path | `open` + `record_verdict` + `release` | 4,200 | 250 | 1,150 | 0 |", out1)
        # M2 silence-pay path: 1000 + 1500 = 2,500 CPU
        self.assertIn("| M2 silence-pay path | `open` + `settle` | 2,500 | 300 | 900 | 0 |", out1)
        # Metered close path: 1000 + 2500 = 3,500 CPU
        self.assertIn("| Metered close path | `open` + `close_meter` | 3,500 | 350 | 1,100 | 0 |", out1)

    def test_optional_extend_pact_ttl_flag(self) -> None:
        # Without extend_pact_ttl in budget.toml -> handles cleanly without crashing
        costs_no_ttl = MODULE.load_costs(self.budget_path)
        out_no_ttl = MODULE.render_comparison(costs_no_ttl, include_extend_ttl=True)
        self.assertIn("`extend_pact_ttl`", out_no_ttl)
        self.assertIn("| M2 happy path | `open` + `record_verdict` + `settle` + `extend_pact_ttl` | 4,500 |", out_no_ttl)

        # With extend_pact_ttl in budget.toml -> adds its cost to every path
        self.budget_path.write_text(SAMPLE_BUDGET_WITH_TTL, encoding="utf-8")
        costs_with_ttl = MODULE.load_costs(self.budget_path)
        out_with_ttl = MODULE.render_comparison(costs_with_ttl, include_extend_ttl=True)
        self.assertIn("| M2 happy path | `open` + `record_verdict` + `settle` + `extend_pact_ttl` | 5,000 | 350 | 1,300 | 0 |", out_with_ttl)

    def test_missing_entrypoint_fails_closed(self) -> None:
        broken = SAMPLE_BUDGET.replace(
            "close_meter     = { instructions = 2_500, disk_read_bytes = 250, write_bytes = 600 }\n",
            "",
        )
        self.budget_path.write_text(broken, encoding="utf-8")
        with self.assertRaises(ValueError):
            MODULE.load_costs(self.budget_path)

    def test_negative_metric_fails_closed(self) -> None:
        broken = SAMPLE_BUDGET.replace("instructions = 1_000", "instructions = -1")
        self.budget_path.write_text(broken, encoding="utf-8")
        with self.assertRaises(ValueError):
            MODULE.load_costs(self.budget_path)

    def test_main_repo_files_and_missing_file_exit_code(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = MODULE.main([
                "--budget", str(repo_root / "budget.toml"),
                "--bench-json", str(repo_root / "docs/benchmarks/2026-10-28-testnet.json"),
            ])
        self.assertEqual(rc, 0, stderr.getvalue())
        self.assertIn("Metered close path", stdout.getvalue())

        rc_missing = MODULE.main(["--budget", str(self.root / "missing.toml"), "--no-bench-json"])
        self.assertEqual(rc_missing, 1)


if __name__ == "__main__":
    unittest.main()
