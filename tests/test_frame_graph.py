"""Tests for FrameGraph Changes 1-5: declarative rule graph, quote-pinned facts/terms,
conditional Lean-certified settlement trees, nuanced attenuation, and graph-only explanations.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unittest
from pathlib import Path

from mechanism.deal_graph import DealConstraintSpec, DealGraph, LeverSpec
from mechanism.frame_graph import (
    PinnedContractTermNode,
    PinnedFactNode,
    evaluate_claim_against_rule_graph,
    load_verified_rule_graph,
    render_grounded_explanation,
    solve_conditional_frame_graph,
    verify_pinned_text,
)

ROOT = Path(__file__).resolve().parent.parent


class TestFrameGraph(unittest.TestCase):
    def test_change_1_all_rules_in_graph_trace_to_pinned_holdings(self) -> None:
        rules, case_index = load_verified_rule_graph()
        self.assertGreaterEqual(len(rules), 6)
        for r in rules:
            self.assertIn(r.cited_precedent_id, case_index)
            self.assertEqual(case_index[r.cited_precedent_id]["voice"], "holding")
            self.assertEqual(len(case_index[r.cited_precedent_id]["source_sha256"]), 64)

        # An integration clause alone does not dispose of a pre-signing promise claim: the SIGA bar
        # applies only where a fully integrated, enforceable contract governs the promise at issue,
        # so the status is OPEN on those two conditions (no typed-in attenuation weight).
        ev_open = evaluate_claim_against_rule_graph(
            "pre_signing_term_sheet_promise",
            {"has_integration_clause": True},
            rules,
        )
        self.assertEqual(ev_open["status"], "OPEN")
        self.assertEqual(
            sorted(q["id"] for q in ev_open["open_questions"]),
            ["contract_governs_the_promise_at_issue", "fully_integrated_enforceable_contract"],
        )
        self.assertNotIn("weight_bps", ev_open)

        # Once both conditions are established the bar applies.
        ev_closed = evaluate_claim_against_rule_graph(
            "pre_signing_term_sheet_promise",
            {"has_integration_clause": True},
            rules,
            premise_status={
                "contract_governs_the_promise_at_issue": "stipulated",
                "fully_integrated_enforceable_contract": "stipulated",
            },
        )
        self.assertEqual(ev_closed["status"], "BARRED")

        # Hard bar when explicit anti-reliance clause is present (ABRY Partners)
        ev_bar = evaluate_claim_against_rule_graph(
            "extra_contractual_fraud",
            {"has_explicit_anti_reliance_clause": True},
            rules,
        )
        self.assertEqual(ev_bar["status"], "BARRED")
        self.assertEqual(ev_bar["applied_rules"], ["R1_ANTI_RELIANCE_BAR"])

    def test_changes_2_and_3_quote_pinned_facts_and_contract_terms(self) -> None:
        doc_text = "Section 12.7(E): On or after the occurrence of an Event of Default, Landlord shall be entitled to 100% of Profits."
        doc_sha = hashlib.sha256(doc_text.encode("utf-8")).hexdigest()
        quote = "On or after the occurrence of an Event of Default, Landlord shall be entitled to 100% of Profits."
        off = doc_text.index(quote)

        self.assertTrue(verify_pinned_text(doc_text, doc_sha, quote, off))
        # Tampered hash or tampered quote fails closed
        self.assertFalse(verify_pinned_text(doc_text, "0" * 64, quote, off))
        self.assertFalse(verify_pinned_text(doc_text, doc_sha, quote.replace("100%", "50%"), off))

    def test_changes_4_and_5_conditional_lean_tree_and_grounded_explanation(self) -> None:
        rules, case_index = load_verified_rule_graph()
        ex_text = "Email Exhibit E1 (2028-04-02): Landlord asserts two prior cured Events of Default occurred in Rent Year 2."
        ex_sha = hashlib.sha256(ex_text.encode("utf-8")).hexdigest()
        ex_quote = "two prior cured Events of Default occurred in Rent Year 2."

        ct_text = "Section 12.7(E): On or after the occurrence of an Event of Default, Landlord gets 100% of Sublease Profits."
        ct_sha = hashlib.sha256(ct_text.encode("utf-8")).hexdigest()
        ct_quote = "Landlord gets 100% of Sublease Profits."

        fact_default = PinnedFactNode(
            fact_id="F1_prior_default_occurred",
            description="Whether a prior Event of Default occurred under Section 15.1",
            status="disputed",
            exhibit_id="E1",
            exhibit_sha256=ex_sha,
            verbatim_quote=ex_quote,
            quote_char_offset=ex_text.index(ex_quote),
        )
        term_12_7e = PinnedContractTermNode(
            term_id="sublease_profit_override",
            section_citation="Section 12.7(E) (p. 36)",
            doc_sha256=ct_sha,
            verbatim_quote=ct_quote,
            quote_char_offset=ct_text.index(ct_quote),
            value="100% Landlord if prior default else 50/50",
            cross_model_agreed=False,  # Astra missed it; Neon & Fable caught it -> flagged for GC!
        )

        # Build conditional DealGraph across F1 = False vs F1 = True (zero arbitrary win_probability!)
        def build_world_dg(world: dict[str, bool]) -> DealGraph:
            has_default = world["F1_prior_default_occurred"]
            # If prior default occurred (Sec. 12.7(E)), Tenant keeps $0 sublease profit -> Landlord gets +$79k baseline;
            # If no prior default (Sec. 12.6), 50/50 split -> Landlord +$39k, Tenant +$39k.
            batna_a = 1079 if has_default else 1039
            batna_b = -1079 if has_default else -1039
            return DealGraph(
                deal_id=f"COGENT_DEF_{int(has_default)}",
                batna_a=batna_a,
                batna_b=batna_b,
                levers=(
                    LeverSpec("annual_rent_k", (950, 1200), is_cash_transfer=True),
                    LeverSpec("waive_12_7E_override", (0, 1), False, -15, 45),
                    LeverSpec("extend_term_24m", (0, 1), False, 55, -20),
                ),
                constraints=(
                    DealConstraintSpec("var_bounds", {"var": "annual_rent_k", "lo": 950, "hi": 1200}),
                    DealConstraintSpec("var_bounds", {"var": "waive_12_7E_override", "lo": 0, "hi": 1}),
                    DealConstraintSpec("var_bounds", {"var": "extend_term_24m", "lo": 0, "hi": 1}),
                    DealConstraintSpec(
                        "implies_ge",
                        {"cond_var": "waive_12_7E_override", "cond_min": 1, "target_var": "extend_term_24m", "min_val": 1},
                    ),
                ),
            )

        t0 = time.perf_counter()
        cond = solve_conditional_frame_graph([fact_default], build_world_dg, verify_in_lean=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertEqual(cond["n_branches"], 2)
        self.assertTrue(cond["all_branches_lean_certified"])
        self.assertEqual(cond["party_a_utility_swing"], 40)  # Exact $40k/yr exposure swing from Sec. 12.7(E)!
        self.assertLess(elapsed_ms, 5000.0)

        claim_evals = [
            {
                "claim_type": "pre_signing_term_sheet_promise",
                **evaluate_claim_against_rule_graph("pre_signing_term_sheet_promise", {"has_integration_clause": True}, rules),
            },
            {
                "claim_type": "extra_contractual_fraud",
                **evaluate_claim_against_rule_graph("extra_contractual_fraud", {"has_explicit_anti_reliance_clause": True}, rules),
            },
        ]
        sentences = render_grounded_explanation(
            claim_evals, rules, case_index, [term_12_7e], [fact_default], cond
        )
        self.assertEqual(len(sentences), 6)
        # Every single sentence in the explanation layer MUST end with a pinned citation bracket `[...].`
        for s in sentences:
            self.assertIsNotNone(re.search(r"\[[^\]]+\]\.$", s), f"Ungrounded sentence: {s}")


if __name__ == "__main__":
    unittest.main()
