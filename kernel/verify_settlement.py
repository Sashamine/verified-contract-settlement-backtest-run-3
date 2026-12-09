"""Certify I4 over the schema's integer quantities using the pinned Lean distribution."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage


KERNEL = Path(__file__).resolve().parent
CONTEXT_FIELDS = (
    "total_company_shares_before", "other_shareholders_shares", "founder_vested_shares",
    "founder_unvested_shares", "company_escrow_cash_cents", "written_cure_notice_given",
    "cure_days_afforded", "days_since_closing",
)
CLAUSE_FIELDS = (
    "cure_notice_required_for_cause", "cure_window_days", "indemnity_basket_cents",
    "indemnity_basket_type", "indemnity_cap_cents", "indemnity_survival_days",
)
PACKAGE_FIELDS = (
    "cash_company_to_founder_cents", "cash_founder_to_company_cents",
    "founder_vested_shares_retained", "founder_vested_shares_repurchased",
    "founder_unvested_shares_accelerated", "founder_unvested_shares_forfeited",
    "treasury_returned_shares",
)


def _literal(name, value):
    if name in ("written_cure_notice_given", "cure_notice_required_for_cause",
                "is_unilateral_cause_enforcement"):
        if type(value) is bool:
            return "true" if value else "false"
    elif name == "indemnity_basket_type":
        if type(value) is str and value in ("deductible", "tipping"):
            return "." + value
    elif type(value) is int and value >= 0:
        return str(value)
    raise ValueError(f"Invalid Lean input for {name}")


def _record(source, names, **extra):
    fields = {name: getattr(source, name) for name in names}
    fields.update(extra)
    return "{ " + ", ".join(f"{k} := {_literal(k, v)}" for k, v in fields.items()) + " }"


def verify_settlement_with_lean(
    ctx: CapTableAndDisputeContext, clause: ClausePacket, pkg: SettlementPackage,
    is_unilateral_cause_enforcement: bool = False, lean_bin: str | None = None,
    *, gross_indemnity_loss_cents: int = 0,
) -> dict:
    """Certify modeled terms. Supply established pre-basket loss for a positive recovery.

    The shared schema has no established-loss field. The declared amount and the
    enforcement mode are premises supplied by the caller. The escrow is the
    dedicated dispute pool. Warrant terms do not enter I4.
    """
    receipt = dict(certified=False, reason="", model_sha256=None, proof_sha256=None, axioms=[])
    try:
        model = (KERNEL / "Model.lean").read_bytes()
        receipt["model_sha256"] = hashlib.sha256(model).hexdigest()
        pin = json.loads((KERNEL / "TOOLCHAIN_PIN.json").read_text())
        binary = Path(pin["binary"] if lean_bin is None else lean_bin).resolve(strict=True)
        if hashlib.sha256(binary.read_bytes()).hexdigest() != pin["sha256"]:
            raise ValueError("Lean binary SHA-256 mismatch")

        context = _record(ctx, CONTEXT_FIELDS, gross_indemnity_loss_cents=gross_indemnity_loss_cents)
        rules = _record(clause, CLAUSE_FIELDS)
        package = _record(pkg, PACKAGE_FIELDS, is_unilateral_cause_enforcement=is_unilateral_cause_enforcement)
        proof = model + (
            f"\nprivate def ctx : CapTableAndDisputeContext := {context}\n"
            f"private def clause : ClausePacket := {rules}\n"
            f"private def pkg : SettlementPackage := {package}\n"
            "theorem instance_certified : checkSettlement ctx clause pkg = true := by decide\n"
            "#print axioms instance_certified\n"
        ).encode()
        receipt["proof_sha256"] = hashlib.sha256(proof).hexdigest()
        with tempfile.TemporaryDirectory(prefix="settlement-") as tmp:
            def run(*args):
                return subprocess.run(
                    [str(binary), *args], cwd=tmp, env={}, capture_output=True,
                    text=True, timeout=60,
                )

            version = run("--version")
            if version.returncode or not version.stdout.startswith(f"Lean (version {pin['version']},"):
                raise ValueError("Lean binary version mismatch")
            Path(tmp, "Instance.lean").write_bytes(proof)
            result = run("-DwarningAsError=true", "Instance.lean")
        output = (result.stdout + result.stderr).strip()
        deps = re.search(r"depends on axioms:\s*\[([^\]]*)\]", output)
        if deps:
            receipt["axioms"] = [name.strip() for name in deps[1].split(",")]
        if result.returncode:
            receipt["reason"] = f"Lean proof failed: {output}"
        elif output == "'instance_certified' does not depend on any axioms":
            receipt.update(certified=True, reason="Lean certified the settlement")
        else:
            receipt["reason"] = "Lean did not confirm an axiom-free proof"
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        receipt["reason"] = str(exc)
    return receipt
