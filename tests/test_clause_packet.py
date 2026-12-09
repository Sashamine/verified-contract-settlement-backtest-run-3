"""Invariant I1: CLAUSE_PACKET.json is schema-valid and consistent with DRAPER_SETTLEMENT_CLAUSE.md."""
from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shared.schema import ClausePacket, PrecedentEntry  # noqa: E402

PACKET_PATH = ROOT / "clause" / "CLAUSE_PACKET.json"
CLAUSE_PATH = ROOT / "clause" / "DRAPER_SETTLEMENT_CLAUSE.md"
CASES_PATH = ROOT / "cases" / "CASES.json"


def load_packet_dict() -> dict:
    return json.loads(PACKET_PATH.read_text(encoding="utf-8"))


def schedule_1(md: str) -> dict[str, str]:
    """Parse the `| key | value |` rows of Schedule 1 in the clause markdown."""
    section = md.split("## Schedule 1", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, str] = {}
    for line in section.splitlines():
        m = re.fullmatch(r"\|\s*([a-z_0-9]+)\s*\|\s*(.+?)\s*\|", line.strip())
        if m and m.group(1) != "key":
            rows[m.group(1)] = m.group(2)
    return rows


class TestClausePacketSchema(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = load_packet_dict()
        self.packet = ClausePacket.from_dict(self.raw)

    def test_from_dict_and_validate_clean(self) -> None:
        self.assertEqual(self.packet.validate(), [])

    def test_no_unknown_keys(self) -> None:
        known = set(ClausePacket.__dataclass_fields__)
        self.assertEqual(set(self.raw) - known, set())
        self.assertEqual(known - set(self.raw), set())

    def test_integer_cent_and_day_fields_are_ints(self) -> None:
        for key in ("pre_arbitration_gate_days", "cure_window_days", "double_trigger_acceleration_pct",
                    "indemnity_basket_cents", "indemnity_cap_cents", "indemnity_survival_days",
                    "calderbank_zopa_buffer_bps"):
            self.assertIs(type(self.raw[key]), int, key)
        for key in ("cure_notice_required_for_cause", "has_explicit_anti_reliance_clause", "has_integration_clause",
                    "express_repurchase_call_right", "calderbank_fee_shifting_enabled"):
            self.assertIs(type(self.raw[key]), bool, key)

    def test_series_a_parameters(self) -> None:
        p = self.packet
        self.assertEqual(p.governing_law, "Delaware")
        self.assertEqual(p.pre_arbitration_gate_days, 14)
        self.assertEqual(p.cure_window_days, 15)
        self.assertTrue(p.cure_notice_required_for_cause)
        self.assertEqual(p.indemnity_basket_cents, 5_000_000)  # $50,000
        self.assertEqual(p.indemnity_basket_type, "deductible")
        self.assertEqual(p.indemnity_cap_cents, 50_000_000)  # $500,000
        self.assertEqual(p.indemnity_survival_days, 540)
        self.assertTrue(p.calderbank_fee_shifting_enabled)
        self.assertEqual(p.calderbank_zopa_buffer_bps, 500)
        self.assertTrue(p.has_explicit_anti_reliance_clause and p.has_integration_clause)
        self.assertTrue(p.express_repurchase_call_right)

    def test_rule_408_and_draa_hooks(self) -> None:
        self.assertIn("FRE", self.packet.confidentiality_regime)
        self.assertIn("DRE_408", self.packet.confidentiality_regime)
        self.assertIn("10 Del. C. § 5801", self.packet.arbitration_fallback)
        self.assertIn("JAMS", self.packet.arbitration_fallback)

    def test_public_policy_carveouts(self) -> None:
        carve = set(self.packet.delaware_public_policy_carveouts)
        for required in ("intentional_contractual_fraud", "bad_faith_litigation_conduct", "non_waivable_statutory_claims"):
            self.assertIn(required, carve)


class TestClauseMarkdownConsistency(unittest.TestCase):
    def setUp(self) -> None:
        self.md = CLAUSE_PATH.read_text(encoding="utf-8")
        self.raw = load_packet_dict()

    def test_schedule_1_matches_packet_exactly(self) -> None:
        rows = schedule_1(self.md)
        self.assertEqual(set(rows), set(self.raw))
        for key, value in self.raw.items():
            if isinstance(value, bool):
                expected = "true" if value else "false"
            elif isinstance(value, list):
                expected = ", ".join(value)
            else:
                expected = str(value)
            self.assertEqual(rows[key], expected, key)

    def test_prose_states_the_same_numbers(self) -> None:
        for phrase in ("fourteen (14) days", "fifteen (15) days", "$50,000", "5,000,000 cents", "$500,000",
                       "50,000,000 cents", "540 days", "500 basis points", "One hundred percent (100%)"):
            self.assertIn(phrase, self.md, phrase)

    def test_prose_contains_required_legal_hooks(self) -> None:
        for phrase in ("10 Del. C. § 5801", "JAMS", "Federal Rule of Evidence 408", "D.R.E. 408",
                       "condition precedent", "Typed Claim Tree", "Sealed simultaneous exchange", "Blind evaluation",
                       "Calderbank", "Two-sided", "anti-reliance", "Integration", "8 Del. C. § 160",
                       "8 Del. C. § 115", "State of Delaware"):
            self.assertIn(phrase, self.md, phrase)

    def test_every_carveout_is_named_in_prose(self) -> None:
        sec9 = self.md.split("## Section 9", 1)[1].split("\n## Section 10", 1)[0]
        for carve in self.raw["delaware_public_policy_carveouts"]:
            self.assertIn(f"`{carve}`", sec9, carve)

    def test_cited_precedent_entries_exist_and_holdings_are_holdings(self) -> None:
        entries = {d["entry_id"]: PrecedentEntry.from_dict(d)
                   for d in json.loads(CASES_PATH.read_text(encoding="utf-8"))["entries"]}
        cited = set(re.findall(r"`([a-z]+-\d{4}-[a-z0-9]+-[a-z0-9-]+)`", self.md))
        self.assertTrue(cited)
        self.assertEqual(cited - set(entries), set(), "clause cites unknown CASES.json entries")
        for line in self.md.split("## Schedule 2", 1)[1].splitlines():
            m = re.search(r"`([a-z0-9-]+)`.*\|\s*(holding|dissent|dicta|expressly_reserved)", line)
            if m:
                self.assertEqual(entries[m.group(1)].voice, m.group(2), m.group(1))


class TestNegativeValidation(unittest.TestCase):
    def mutate(self, **changes) -> list[str]:
        d = copy.deepcopy(load_packet_dict())
        d.update(changes)
        return ClausePacket.from_dict(d).validate()

    def test_cap_below_basket_rejected(self) -> None:
        errs = self.mutate(indemnity_cap_cents=4_999_999)
        self.assertTrue(any("indemnity_cap_cents" in e for e in errs), errs)

    def test_negative_basket_rejected(self) -> None:
        self.assertTrue(self.mutate(indemnity_basket_cents=-1))

    def test_non_delaware_law_rejected(self) -> None:
        for law in ("New York", "delaware", "Delaware (as modified)", ""):
            errs = self.mutate(governing_law=law)
            self.assertTrue(any("governing_law" in e for e in errs), law)

    def test_missing_408_rejected(self) -> None:
        errs = self.mutate(confidentiality_regime="CONFIDENTIAL_NDA_ONLY")
        self.assertTrue(any("408" in e for e in errs), errs)

    def test_gate_days_out_of_range_rejected(self) -> None:
        self.assertTrue(self.mutate(pre_arbitration_gate_days=0))
        self.assertTrue(self.mutate(pre_arbitration_gate_days=61))

    def test_bad_basket_type_acceleration_survival_and_buffer_rejected(self) -> None:
        self.assertTrue(self.mutate(indemnity_basket_type="first_dollar"))
        self.assertTrue(self.mutate(double_trigger_acceleration_pct=101))
        self.assertTrue(self.mutate(indemnity_survival_days=0))
        self.assertTrue(self.mutate(calderbank_zopa_buffer_bps=5001))
        self.assertTrue(self.mutate(cure_window_days=-1))

    def test_missing_required_key_raises(self) -> None:
        d = load_packet_dict()
        del d["governing_law"]
        with self.assertRaises(KeyError):
            ClausePacket.from_dict(d)


if __name__ == "__main__":
    unittest.main()
