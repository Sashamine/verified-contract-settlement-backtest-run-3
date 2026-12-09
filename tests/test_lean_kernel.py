import hashlib
import json
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest

from kernel.verify_settlement import KERNEL, verify_settlement_with_lean
from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage


class LeanKernelTests(unittest.TestCase):
    def setUp(self):
        self.ctx = CapTableAndDisputeContext(
            scenario_id="test", title="Disputed termination", total_company_shares_before=10_000_000,
            other_shareholders_shares=8_000_000, founder_vested_shares=1_500_000,
            founder_unvested_shares=500_000, company_escrow_cash_cents=90_000,
            series_a_senior_pref_cents=100_000_000, written_cure_notice_given=False,
            cure_days_afforded=0, days_since_closing=365, repurchase_cost_per_share_cents=1,
            founder_share_value_cents=10, investor_share_cost_cents=15, founder_arb_cost_cents=0,
            investor_arb_cost_cents=0,
        )
        self.clause = ClausePacket(
            packet_id="test", version="1", governing_law="Delaware", confidentiality_regime="FRE_408",
            pre_arbitration_gate_days=14, arbitration_fallback="JAMS", cure_notice_required_for_cause=True,
            cure_window_days=15, has_explicit_anti_reliance_clause=True, has_integration_clause=True,
            express_repurchase_call_right=True, double_trigger_acceleration_pct=50,
            indemnity_basket_cents=1000, indemnity_basket_type="deductible", indemnity_cap_cents=5000,
            indemnity_survival_days=365, calderbank_fee_shifting_enabled=True, calderbank_zopa_buffer_bps=0,
        )
        self.pkg = SettlementPackage(
            cash_company_to_founder_cents=90_000, cash_founder_to_company_cents=0,
            founder_vested_shares_retained=1_400_000, founder_vested_shares_repurchased=100_000,
            founder_unvested_shares_accelerated=250_000, founder_unvested_shares_forfeited=250_000,
            treasury_returned_shares=350_000,
        )

    def check(self, expected, *, ctx=None, clause=None, pkg=None, **options):
        receipt = verify_settlement_with_lean(
            ctx or self.ctx, clause or self.clause, pkg or self.pkg, **options,
        )
        self.assertEqual(receipt["certified"], expected, receipt["reason"])
        if expected:
            self.assertEqual(receipt["axioms"], [])
        else:
            self.assertIn("checkSettlement ctx clause pkg = true\nis false", receipt["reason"])
        return receipt

    def test_model_and_general_proofs(self):
        model = KERNEL / "Model.lean"
        lean = json.loads((KERNEL / "TOOLCHAIN_PIN.json").read_text())["binary"]
        self.assertNotRegex(model.read_text(), r"\b(sorry|axiom|native_decide)\b")
        names = ("certified_conserves_total_shares", "certified_respects_escrow_and_indemnity_cap",
                 "certified_refuses_invalid_unilateral_cause", "certified_no_wash_cash")
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp, "Audit.lean")
            audit.write_text(model.read_text() + "".join(f"\n#print axioms {name}" for name in names))
            for file in (model, audit):
                result = subprocess.run([lean, "-DwarningAsError=true", file], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.splitlines(), [f"'{n}' does not depend on any axioms" for n in names])

    def test_bilateral_and_receipt(self):
        receipt = self.check(True)
        self.assertEqual(receipt["model_sha256"], hashlib.sha256((KERNEL / "Model.lean").read_bytes()).hexdigest())
        self.assertRegex(receipt["proof_sha256"], r"^[0-9a-f]{64}$")

    def test_share_conservation(self):
        for field in ("founder_vested_shares_retained", "founder_unvested_shares_forfeited",
                      "treasury_returned_shares"):
            with self.subTest(field=field):
                self.check(False, pkg=replace(self.pkg, **{field: getattr(self.pkg, field) + 1}))
        self.check(False, ctx=replace(self.ctx, total_company_shares_before=10_000_001))
        self.check(False, pkg=replace(self.pkg, founder_vested_shares_retained=1_400_001,
                                      founder_unvested_shares_accelerated=249_999))

    def test_direction_and_escrow(self):
        self.check(False, pkg=replace(self.pkg, cash_company_to_founder_cents=90_001))
        self.check(False, pkg=replace(self.pkg, cash_founder_to_company_cents=1),
                   gross_indemnity_loss_cents=1001)

    def test_indemnity(self):
        for kind, loss, recovery, age, accepted in (
            ("deductible", 6000, 5000, 365, True), ("deductible", 7000, 5001, 365, False),
            ("deductible", 1001, 2, 365, False), ("deductible", 1001, 1, 366, False),
            ("tipping", 1000, 1, 365, False), ("tipping", 1001, 1001, 365, True),
            ("tipping", 1001, 1002, 365, False),
        ):
            with self.subTest(kind=kind, loss=loss, recovery=recovery, age=age):
                self.check(accepted, ctx=replace(self.ctx, days_since_closing=age),
                           pkg=replace(self.pkg, cash_company_to_founder_cents=0,
                                       cash_founder_to_company_cents=recovery),
                           clause=replace(self.clause, indemnity_basket_type=kind),
                           gross_indemnity_loss_cents=loss)
        self.check(False, pkg=replace(self.pkg, cash_company_to_founder_cents=0,
                                      cash_founder_to_company_cents=1))

    def test_unilateral_notice(self):
        for notice, days, expected in ((False, 15, False), (True, 14, False), (True, 15, True)):
            with self.subTest(notice=notice, days=days):
                self.check(expected, ctx=replace(self.ctx, written_cure_notice_given=notice,
                                                 cure_days_afforded=days), is_unilateral_cause_enforcement=True)
        for vested, unvested in ((1, 0), (0, 1), (0, 0)):
            with self.subTest(vested=vested, unvested=unvested):
                pkg = replace(self.pkg, founder_vested_shares_retained=1_500_000 - vested,
                              founder_vested_shares_repurchased=vested, founder_unvested_shares_forfeited=unvested,
                              founder_unvested_shares_accelerated=500_000 - unvested,
                              treasury_returned_shares=vested + unvested)
                self.check(vested + unvested == 0, pkg=pkg, is_unilateral_cause_enforcement=True)
        self.check(True, clause=replace(self.clause, cure_notice_required_for_cause=False),
                   is_unilateral_cause_enforcement=True)

    def test_untrusted_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "lean")
            for reason in ("No such file", "SHA-256 mismatch"):
                receipt = verify_settlement_with_lean(self.ctx, self.clause, self.pkg, lean_bin=str(fake))
                self.assertFalse(receipt["certified"])
                self.assertIn(reason, receipt["reason"])
                fake.write_text("#!/bin/sh\nexit 0\n")
                fake.chmod(0o700)
