"""Canonical schema & validation contract shared across Lanes A (Claude), B (Neon), and C (GPT/Codex).

All monetary quantities use integer cents (`*_cents: int`) and all equity quantities use integer shares
(`*_shares: int`) so Python solvers and Lean 4 theorems agree bit-for-bit with zero floating-point drift.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VALID_VOICES = frozenset({"holding", "dicta", "dissent", "expressly_reserved"})
VALID_RELATION_STRENGTHS = frozenset(
    {
        "necessary",
        "sufficient_on_case_facts",
        "universal_sufficient",
        "material_factor",
        "bars_claim",
        "not_decided",
    }
)
VALID_CLAIM_TYPES = frozenset(
    {
        "cause_repurchase_forfeiture",
        "wrongful_termination_acceleration",
        "extra_contractual_fraud",
        "intentional_contractual_fraud",
        "implied_covenant_override_express_right",
        "pre_signing_term_sheet_promise",
        "material_adverse_effect_excuse",
        "indemnity_breach_reimbursement",
    }
)
VALID_FACT_STATUSES = frozenset({"verified_exhibit", "stipulated", "disputed", "false", "missing"})


@dataclass(frozen=True)
class ClausePacket:
    """Machine-readable Delaware venture term-sheet / SHA Tier-1 settlement rule packet (`CLAUSE_PACKET.json`)."""

    packet_id: str
    version: str
    governing_law: str  # must equal "Delaware"
    confidentiality_regime: str  # e.g. "FRE_408_AND_DELAWARE_DRE_408"
    pre_arbitration_gate_days: int  # e.g. 14
    arbitration_fallback: str  # e.g. "Delaware Rapid Arbitration Act (10 Del. C. § 5801) / JAMS"
    cure_notice_required_for_cause: bool
    cure_window_days: int
    has_explicit_anti_reliance_clause: bool
    has_integration_clause: bool
    express_repurchase_call_right: bool
    double_trigger_acceleration_pct: int  # 0..100
    indemnity_basket_cents: int
    indemnity_basket_type: str  # "deductible" | "tipping"
    indemnity_cap_cents: int
    indemnity_survival_days: int
    calderbank_fee_shifting_enabled: bool
    calderbank_zopa_buffer_bps: int  # basis points tolerance around verified ZOPA offer
    delaware_public_policy_carveouts: list[str] = field(default_factory=list)

    def validate(self) -> list[str]:
        errs: list[str] = []
        if self.governing_law != "Delaware":
            errs.append("governing_law must be 'Delaware'")
        if "408" not in self.confidentiality_regime:
            errs.append("confidentiality_regime must reference Rule 408 settlement privilege")
        if not (1 <= self.pre_arbitration_gate_days <= 60):
            errs.append("pre_arbitration_gate_days must be in 1..60")
        if self.cure_window_days < 0:
            errs.append("cure_window_days must be >= 0")
        if not (0 <= self.double_trigger_acceleration_pct <= 100):
            errs.append("double_trigger_acceleration_pct must be in 0..100")
        if self.indemnity_basket_type not in ("deductible", "tipping"):
            errs.append("indemnity_basket_type must be 'deductible' or 'tipping'")
        if self.indemnity_basket_cents < 0 or self.indemnity_cap_cents < self.indemnity_basket_cents:
            errs.append("indemnity_cap_cents must be >= indemnity_basket_cents >= 0")
        if self.indemnity_survival_days <= 0:
            errs.append("indemnity_survival_days must be > 0")
        if not (0 <= self.calderbank_zopa_buffer_bps <= 5000):
            errs.append("calderbank_zopa_buffer_bps must be in 0..5000")
        return errs

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClausePacket":
        return cls(
            packet_id=str(data["packet_id"]),
            version=str(data["version"]),
            governing_law=str(data["governing_law"]),
            confidentiality_regime=str(data["confidentiality_regime"]),
            pre_arbitration_gate_days=int(data["pre_arbitration_gate_days"]),
            arbitration_fallback=str(data["arbitration_fallback"]),
            cure_notice_required_for_cause=bool(data["cure_notice_required_for_cause"]),
            cure_window_days=int(data["cure_window_days"]),
            has_explicit_anti_reliance_clause=bool(data["has_explicit_anti_reliance_clause"]),
            has_integration_clause=bool(data["has_integration_clause"]),
            express_repurchase_call_right=bool(data["express_repurchase_call_right"]),
            double_trigger_acceleration_pct=int(data["double_trigger_acceleration_pct"]),
            indemnity_basket_cents=int(data["indemnity_basket_cents"]),
            indemnity_basket_type=str(data["indemnity_basket_type"]),
            indemnity_cap_cents=int(data["indemnity_cap_cents"]),
            indemnity_survival_days=int(data["indemnity_survival_days"]),
            calderbank_fee_shifting_enabled=bool(data["calderbank_fee_shifting_enabled"]),
            calderbank_zopa_buffer_bps=int(data["calderbank_zopa_buffer_bps"]),
            delaware_public_policy_carveouts=list(data.get("delaware_public_policy_carveouts", [])),
        )


@dataclass(frozen=True)
class PrecedentEntry:
    """Single typed proposition from a saved Delaware judicial opinion (`CASES.json` -> `entries`)."""

    entry_id: str
    case_name: str
    citation: str
    court: str
    decision_date: str  # YYYY-MM-DD
    source_file: str  # relative path under cases/SOURCES/
    source_url: str
    source_sha256: str
    verbatim_quote: str
    voice: str  # VALID_VOICES
    relation_strength: str  # VALID_RELATION_STRENGTHS
    doctrinal_topic: str
    required_elements: list[str] = field(default_factory=list)
    bars_claim_types: list[str] = field(default_factory=list)
    notes: str = ""

    def validate(self) -> list[str]:
        errs: list[str] = []
        if self.voice not in VALID_VOICES:
            errs.append(f"{self.entry_id}: invalid voice {self.voice!r}")
        if self.relation_strength not in VALID_RELATION_STRENGTHS:
            errs.append(f"{self.entry_id}: invalid relation_strength {self.relation_strength!r}")
        for ct in self.bars_claim_types:
            if ct not in VALID_CLAIM_TYPES:
                errs.append(f"{self.entry_id}: unknown barred claim_type {ct!r}")
        if len(self.source_sha256) != 64:
            errs.append(f"{self.entry_id}: source_sha256 must be 64 hex chars")
        if len(self.verbatim_quote.strip()) < 25:
            errs.append(f"{self.entry_id}: verbatim_quote too short")
        return errs

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PrecedentEntry":
        return cls(
            entry_id=str(data["entry_id"]),
            case_name=str(data["case_name"]),
            citation=str(data["citation"]),
            court=str(data["court"]),
            decision_date=str(data["decision_date"]),
            source_file=str(data["source_file"]),
            source_url=str(data["source_url"]),
            source_sha256=str(data["source_sha256"]),
            verbatim_quote=str(data["verbatim_quote"]),
            voice=str(data["voice"]),
            relation_strength=str(data["relation_strength"]),
            doctrinal_topic=str(data["doctrinal_topic"]),
            required_elements=list(data.get("required_elements", [])),
            bars_claim_types=list(data.get("bars_claim_types", [])),
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True)
class FactualPremise:
    premise_id: str
    description: str
    status: str  # VALID_FACT_STATUSES
    evidence_ref: str | None = None
    party_withholding_evidence: str | None = None  # "founder" | "investor" | None


@dataclass(frozen=True)
class TypedClaim:
    """FrameGraph-style (`requires / satisfies / refuses`) claim submitted by Founder or Investor."""

    claim_id: str
    claimant: str  # "founder" | "investor"
    claim_type: str  # VALID_CLAIM_TYPES
    cited_entry_ids: list[str]
    required_elements: list[str]
    premises: list[FactualPremise]
    gross_damages_cents: int  # cash claim (before indemnity basket/cap)
    disputed_unvested_shares: int  # unvested shares claimed for acceleration or forfeiture
    disputed_vested_shares: int  # vested shares targeted by cost-repurchase call
    merits_win_prob_bps: int  # 0..10000 conditional on surviving legal pruning


@dataclass(frozen=True)
class CapTableAndDisputeContext:
    """Concrete integer-unit state of a VC-Founder dispute scenario."""

    scenario_id: str
    title: str
    total_company_shares_before: int
    other_shareholders_shares: int
    founder_vested_shares: int
    founder_unvested_shares: int
    repurchase_cost_per_share_cents: int
    founder_share_value_cents: int  # founder's subjective/illiquid valuation per share (e.g. post-tax/409A)
    investor_share_cost_cents: int  # investor's dilution cost per share retained by founder (e.g. preferred FMV)
    company_escrow_cash_cents: int  # bounded cash pool dedicated to dispute/escrow
    series_a_senior_pref_cents: int
    written_cure_notice_given: bool
    cure_days_afforded: int
    days_since_closing: int
    founder_arb_cost_cents: int
    investor_arb_cost_cents: int
    founder_warrant_extension_value_per_month_cents: int = 0
    investor_warrant_extension_cost_per_month_cents: int = 0
    max_warrant_extension_months: int = 24


@dataclass(frozen=True)
class SettlementPackage:
    """Concrete multi-issue settlement package verified by Lean 4 and scored by Pareto solver.

    Direction convention:
    - `net_cash_to_founder_cents >= 0`: positive = company/investor pays founder; negative = founder pays indemnity.
      Wait — to keep Lean 4 natural-number (`Nat`) proofs crystal-clear, we split cash directions explicitly:
      `cash_company_to_founder_cents >= 0` and `cash_founder_to_company_cents >= 0` (at least one is 0).
    """

    cash_company_to_founder_cents: int
    cash_founder_to_company_cents: int
    founder_vested_shares_retained: int
    founder_vested_shares_repurchased: int
    founder_unvested_shares_accelerated: int
    founder_unvested_shares_forfeited: int
    treasury_returned_shares: int
    warrant_extension_months: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
