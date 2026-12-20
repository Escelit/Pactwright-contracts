#!/usr/bin/env python3
"""Unit tests for scripts/budget-diff.py."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT_PATH = Path(__file__).resolve().parent / "budget-diff.py"
SPEC = importlib.util.spec_from_file_location("budget_diff", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


SAMPLE_BUDGET = """
network = "testnet"
source = "pactwright-deployer"

[tier_b]
open           = { instructions = 1_000, disk_read_bytes = 0, write_bytes = 500 }
record_verdict = { instructions = 2_000, disk_read_bytes = 0, write_bytes = 800 }
"""


class BudgetDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.budget_path = self.root / "budget.toml"
        self.measured_path = self.root / "measured.json"
        self.budget_path.write_text(SAMPLE_BUDGET, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_main(self, measured_payload: object) -> tuple[int, str, str]:
        self.measured_path.write_text(json.dumps(measured_payload), encoding="utf-8")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = MODULE.main(["--budget", str(self.budget_path), "--measured", str(self.measured_path)])
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_pass_and_zero_baseline_no_division_by_zero(self) -> None:
        payload = {
            "rows": [
                {"label": "open", "instructions": 800, "disk_read_bytes": 0, "write_bytes": 400},
                {"label": "record_verdict", "instructions": 1500, "disk_read_bytes": 0, "write_bytes": 600},
            ]
        }
        rc, out, err = self._run_main(payload)
        self.assertEqual(rc, 0, err)
        self.assertIn("| `open` | `disk_read_bytes` | 0 | 0 | 0.00% | PASS |", out)
        self.assertIn("PASS", out)
        self.assertNotIn("FAIL", out)

    def test_exact_boundary_passes_and_plus_one_fails(self) -> None:
        exact_payload = {
            "rows": [
                {"label": "open", "instructions": 1000, "disk_read_bytes": 0, "write_bytes": 500},
                {"label": "record_verdict", "instructions": 2000, "disk_read_bytes": 0, "write_bytes": 800},
            ]
        }
        rc_exact, out_exact, err_exact = self._run_main(exact_payload)
        self.assertEqual(rc_exact, 0, err_exact)
        self.assertIn("WARN", out_exact)
        self.assertNotIn("FAIL", out_exact)

        over_payload = {
            "rows": [
                {"label": "open", "instructions": 1001, "disk_read_bytes": 0, "write_bytes": 500},
                {"label": "record_verdict", "instructions": 2000, "disk_read_bytes": 0, "write_bytes": 800},
            ]
        }
        rc_over, out_over, _ = self._run_main(over_payload)
        self.assertEqual(rc_over, 1)
        self.assertIn("FAIL", out_over)

    def test_zero_baseline_nonzero_measured_fails_without_zero_division(self) -> None:
        payload = {
            "rows": [
                {"label": "open", "instructions": 800, "disk_read_bytes": 1, "write_bytes": 400},
                {"label": "record_verdict", "instructions": 1500, "disk_read_bytes": 0, "write_bytes": 600},
            ]
        }
        rc, out, _ = self._run_main(payload)
        self.assertEqual(rc, 1)
        self.assertIn("| `open` | `disk_read_bytes` | 0 | 1 | N/A | FAIL |", out)

    def test_missing_entrypoint_hard_fails(self) -> None:
        payload = {
            "rows": [
                {"label": "open", "instructions": 800, "disk_read_bytes": 0, "write_bytes": 400},
            ]
        }
        rc, _, err = self._run_main(payload)
        self.assertEqual(rc, 1)
        self.assertIn("record_verdict", err)

    def test_invalid_measured_value_fails_closed(self) -> None:
        payload = {
            "rows": [
                {"label": "open", "instructions": -5, "disk_read_bytes": 0, "write_bytes": 400},
                {"label": "record_verdict", "instructions": 1500, "disk_read_bytes": 0, "write_bytes": 600},
            ]
        }
        rc, _, err = self._run_main(payload)
        self.assertEqual(rc, 1)
        self.assertIn("Invalid measured value", err)

    def test_repo_budget_and_testnet_baseline(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = MODULE.main([
                "--budget", str(repo_root / "budget.toml"),
                "--measured", str(repo_root / "docs/benchmarks/2026-10-28-testnet.json"),
            ])
        self.assertEqual(rc, 0, stderr.getvalue())
        self.assertIn("`close_meter`", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
