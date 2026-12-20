#!/usr/bin/env python3
"""Unit tests for scripts/check-budget-toml-schema.py."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT_PATH = Path(__file__).resolve().parent / "check-budget-toml-schema.py"
SPEC = importlib.util.spec_from_file_location("check_budget_toml_schema", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


SAMPLE_LIB_RS = """
use soroban_sdk::{contract, contractimpl};

#[contract]
pub struct PactContract;

#[contractimpl]
impl PactContract {
    pub fn __constructor() {}
    pub fn set_verifier() {}
    pub fn open() {}
    pub fn record_verdict() {}
    pub fn settle() {}
    pub fn close_meter() {}
    pub fn release() {}
    pub fn get_pact() {}
    pub fn get_config() {}
    pub fn extend_pact_ttl() {}
}
"""

VALID_BUDGET_TOML = """
network = "testnet"
source = "pactwright-deployer"

[tier_b]
open           = { instructions = 1_240_000, disk_read_bytes = 310, write_bytes = 1_270 }
record_verdict = { instructions = 1_900_000, disk_read_bytes = 0,   write_bytes = 910 }
settle         = { instructions = 1_380_000, disk_read_bytes = 290, write_bytes = 1_450 }
release        = { instructions = 1_190_000, disk_read_bytes = 150, write_bytes = 1_310 }
close_meter    = { instructions = 2_350_000, disk_read_bytes = 290, write_bytes = 1_550 }
"""

VALID_BASELINE = {
    "rows": [
        {"label": "open", "instructions": 1000000, "disk_read_bytes": 200, "write_bytes": 1000},
        {"label": "record_verdict", "instructions": 1600000, "disk_read_bytes": 0, "write_bytes": 700},
        {"label": "settle", "instructions": 1100000, "disk_read_bytes": 200, "write_bytes": 1200},
        {"label": "release", "instructions": 1000000, "disk_read_bytes": 100, "write_bytes": 1000},
        {"label": "close_meter", "instructions": 2000000, "disk_read_bytes": 200, "write_bytes": 1300},
    ]
}


class CheckBudgetTomlSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.lib_path = self.root / "lib.rs"
        self.budget_path = self.root / "budget.toml"
        self.baseline_path = self.root / "baseline.json"
        self.lib_path.write_text(SAMPLE_LIB_RS, encoding="utf-8")
        self.budget_path.write_text(VALID_BUDGET_TOML, encoding="utf-8")
        self.baseline_path.write_text(json.dumps(VALID_BASELINE), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_valid_schema_and_headroom_passes(self) -> None:
        errors = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertEqual(errors, [])

    def test_missing_entrypoint_fails(self) -> None:
        broken = VALID_BUDGET_TOML.replace(
            "close_meter    = { instructions = 2_350_000, disk_read_bytes = 290, write_bytes = 1_550 }\n",
            "",
        )
        self.budget_path.write_text(broken, encoding="utf-8")
        errors = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertTrue(any("close_meter" in e for e in errors), errors)

    def test_typo_in_entrypoint_fails(self) -> None:
        broken = VALID_BUDGET_TOML.replace("settle ", "setle ")
        self.budget_path.write_text(broken, encoding="utf-8")
        errors = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertTrue(any("setle" in e for e in errors), errors)
        self.assertTrue(any("settle" in e for e in errors), errors)

    def test_zero_or_negative_ceiling_fails(self) -> None:
        broken = VALID_BUDGET_TOML.replace("instructions = 1_240_000", "instructions = 0")
        self.budget_path.write_text(broken, encoding="utf-8")
        errors = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertTrue(any("instructions" in e and "> 0" in e for e in errors), errors)

        broken_neg = VALID_BUDGET_TOML.replace("disk_read_bytes = 310", "disk_read_bytes = -1")
        self.budget_path.write_text(broken_neg, encoding="utf-8")
        errors_neg = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertTrue(any("disk_read_bytes" in e and ">= 0" in e for e in errors_neg), errors_neg)

    def test_insufficient_headroom_fails(self) -> None:
        tight_baseline = {
            "rows": [
                {"label": "open", "instructions": 1200000, "disk_read_bytes": 200, "write_bytes": 1000},
            ]
        }
        self.baseline_path.write_text(json.dumps(tight_baseline), encoding="utf-8")
        errors = MODULE.validate_budget_schema(self.budget_path, self.lib_path, self.baseline_path)
        self.assertTrue(any("1.15x headroom" in e for e in errors), errors)

    def test_main_exit_codes(self) -> None:
        rc = MODULE.main([
            "--budget", str(self.budget_path),
            "--lib", str(self.lib_path),
            "--baseline", str(self.baseline_path),
        ])
        self.assertEqual(rc, 0)

        rc_missing = MODULE.main([
            "--budget", str(self.root / "missing.toml"),
            "--lib", str(self.lib_path),
            "--no-baseline",
        ])
        self.assertEqual(rc_missing, 1)


if __name__ == "__main__":
    unittest.main()
