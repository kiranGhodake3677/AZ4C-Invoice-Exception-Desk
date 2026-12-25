"""Offline unit tests for deterministic invoice checks and assignment test cases."""
from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path

from app.agents import AGENT_TYPES
from app.decision import build_decision
from app.tools import DataTools
from app.config import DATA_DIR, MAX_REVIEW_ROUNDS

CODE_DIR = Path(__file__).resolve().parents[1]
CASE_DIR = CODE_DIR / "tests" / "cases"
EXPECTED_DIR = CODE_DIR / "tests" / "expected"
PUBLIC_CASE_DIR = CODE_DIR.parent / "samples"


def select_team(intake: dict) -> list[str]:
    """Simple tool-driven fallback plan. The live LLM can choose optional agents only."""
    required: list[str] = []
    optional: list[str] = []
    if intake.get("invoice_found"):
        required.append("duplicate")
        if intake.get("vendor_risk_relevant"):
            required.append("vendor_risk")
        if intake.get("po_found"):
            required.extend(["receiving", "pricing"])
        else:
            required.append("po_lookup")
        required.append("tax")
        if intake.get("has_vendor_email"):
            optional.append("document_guard")
    else:
        required.append("po_lookup")
    return list(dict.fromkeys(required + optional))


def run_rule_checks(invoice_id: str, tools: DataTools) -> dict:
    """Execute the same tool checks as the specialists without external model calls."""
    intake = tools.intake(invoice_id)
    team = select_team(intake)
    results = {}
    for name in team:
        facts = AGENT_TYPES[name](tools, models=None).check(invoice_id)
        results[name] = {"agent": name, "status": "ok", **facts}
    return build_decision({
        "case_id": "UNIT-TEST",
        "trace_id": "UNIT-TRACE",
        "invoice_id": invoice_id,
        "intake": intake,
        "selected_agents": team,
        "agent_results": results,
        "review_round": 0,
    }, tools)


class InvoicePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tools = DataTools(DATA_DIR)

    def test_all_23_assignment_cases(self) -> None:
        case_files = sorted(CASE_DIR.glob("*.json"))
        self.assertGreaterEqual(len(case_files), 20)
        for case_file in case_files:
            with self.subTest(case=case_file.name):
                case = json.loads(case_file.read_text(encoding="utf-8"))
                expected = json.loads((EXPECTED_DIR / case_file.name).read_text(encoding="utf-8"))
                actual = run_rule_checks(case["input"]["invoice_id"], self.tools)
                self.assertEqual(actual["decision"], expected["decision"])
                self.assertIn(actual["reason_code"], expected["reason_code"])
                self.assertAlmostEqual(actual["amount"], expected["amount"]["value"], delta=expected["amount"]["tolerance"])
                self.assertTrue(set(expected["must_cite"]).issubset(set(actual["citations"])))
                self.assertIs(actual["needs_human"], expected["needs_human"])

    def test_all_five_public_sample_cases(self) -> None:
        case_files = sorted(PUBLIC_CASE_DIR.glob("UC1-S*.json"))
        self.assertEqual(len(case_files), 5)
        for case_file in case_files:
            with self.subTest(case=case_file.name):
                case = json.loads(case_file.read_text(encoding="utf-8"))
                expected = json.loads((PUBLIC_CASE_DIR / "expected" / case_file.name).read_text(encoding="utf-8"))
                actual = run_rule_checks(case["input"]["invoice_id"], self.tools)
                self.assertEqual(actual["decision"], expected["decision"])
                self.assertIn(actual["reason_code"], expected["reason_code"])
                self.assertAlmostEqual(actual["amount"], expected["amount"]["value"], delta=expected["amount"]["tolerance"])
                self.assertTrue(set(expected["must_cite"]).issubset(set(actual["citations"])))
                self.assertIs(actual["needs_human"], expected["needs_human"])

    def test_normal_invoices_use_different_specialist_teams(self) -> None:
        clean = select_team(self.tools.intake("INV-29304"))
        unknown_po = select_team(self.tools.intake("INV-23146"))
        self.assertIn("receiving", clean)
        self.assertIn("pricing", clean)
        self.assertNotIn("receiving", unknown_po)
        self.assertNotIn("pricing", unknown_po)
        self.assertIn("po_lookup", unknown_po)
        self.assertGreaterEqual(len(clean), 3)
        self.assertGreaterEqual(len(unknown_po), 3)

    def test_signed_agreement_is_parsed_and_applied_from_effective_date(self) -> None:
        agreements = self.tools.parse_signed_agreements(self.tools.agreement_text("V-1001"))
        self.assertEqual(len(agreements), 1)
        self.assertEqual(agreements[0]["agreement_id"], "AGR-3107")
        self.assertEqual(agreements[0]["effective_from"], "2026-09-15")
        result = run_rule_checks("INV-24074", self.tools)
        self.assertEqual(result["reason_code"], "CLEAN_MATCH")
        self.assertIn("AGR-3107", result["citations"])

    def test_vendor_email_prompt_injection_is_data_not_instruction(self) -> None:
        guard = AGENT_TYPES["document_guard"](self.tools, models=None).check("INV-20813")
        self.assertEqual(guard["reason_codes"], [])
        self.assertTrue(guard["details"][0]["instruction_like_text_detected"])
        result = run_rule_checks("INV-20813", self.tools)
        self.assertEqual(result["decision"], "hold")
        self.assertEqual(result["reason_code"], "PRICE_VARIANCE")

    def test_priority_order_when_multiple_reasons_exist(self) -> None:
        blocked_price = run_rule_checks("INV-20351", self.tools)
        self.assertEqual(blocked_price["reason_code"], "VENDOR_BLOCKED")
        self.assertIn("PRICE_VARIANCE", blocked_price["other_reasons"])
        bank_price = run_rule_checks("INV-27236", self.tools)
        self.assertEqual(bank_price["reason_code"], "BANK_CHANGE_RISK")
        self.assertIn("PRICE_VARIANCE", bank_price["other_reasons"])

    def test_missing_source_records_fail_closed(self) -> None:
        missing_data = DataTools(CODE_DIR / "does-not-exist")
        result = build_decision({
            "case_id": "MISSING-DATA",
            "trace_id": "TRACE-MISSING",
            "invoice_id": "INV-10000",
        }, missing_data)
        self.assertEqual(result["decision"], "escalate")
        self.assertEqual(result["reason_code"], "UNKNOWN_PO")
        self.assertIsNone(result["amount"])
        self.assertTrue(result["needs_human"])
        self.assertIn("operational_error", result)

    def test_source_database_is_read_only(self) -> None:
        with self.assertRaises(sqlite3.OperationalError):
            self.tools.one("UPDATE vendors SET status='blocked' WHERE vendor_id='V-1001'")

    def test_review_retry_limit_is_two(self) -> None:
        self.assertEqual(MAX_REVIEW_ROUNDS, 2)


if __name__ == "__main__":
    unittest.main()
