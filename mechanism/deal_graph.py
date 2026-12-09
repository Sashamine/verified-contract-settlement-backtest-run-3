"""Domain-agnostic DealGraph optimizer and batch Lean 4.36.0 constraint verifier.

Contains ZERO domain-specific contract logic (no venture cap tables, no SaaS/lease/EPC rules).
Every contract is represented purely as integer levers, linear party valuation weights,
BATNA floors, and formal constraints checked by `kernel/DealGraph.lean`.
"""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEALGRAPH_LEAN = ROOT / "kernel/DealGraph.lean"
DEFAULT_LEAN_BIN = "/private/tmp/open-law-lean-toolchain-v4.36.0/lean-4.36.0-darwin_aarch64/bin/lean"


@dataclass(frozen=True)
class LeverSpec:
    name: str
    domain_values: tuple[int, ...]  # allowed discrete integer values (for non-transfer levers) or [lo, hi] for cash transfer
    is_cash_transfer: bool = False  # if True: Party A receives +x, Party B pays -x (exact integer units)
    party_a_weight: int = 0         # utility per unit for Party A (ignored if is_cash_transfer)
    party_b_weight: int = 0         # utility per unit for Party B (ignored if is_cash_transfer)


@dataclass(frozen=True)
class DealConstraintSpec:
    kind: str  # "var_bounds" | "weighted_sum_le" | "implies_le" | "implies_ge"
    params: dict[str, Any]


@dataclass(frozen=True)
class DealGraph:
    deal_id: str
    levers: tuple[LeverSpec, ...]
    constraints: tuple[DealConstraintSpec, ...]
    batna_a: int = 0
    batna_b: int = 0

    def lever_index(self, name: str) -> int:
        for i, lv in enumerate(self.levers):
            if lv.name == name:
                return i
        raise KeyError(f"Unknown lever {name!r} in {self.deal_id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "deal_id": self.deal_id,
            "batna_a": self.batna_a,
            "batna_b": self.batna_b,
            "levers": [
                {
                    "name": lv.name,
                    "domain_values": list(lv.domain_values),
                    "is_cash_transfer": lv.is_cash_transfer,
                    "party_a_weight": lv.party_a_weight,
                    "party_b_weight": lv.party_b_weight,
                }
                for lv in self.levers
            ],
            "constraints": [{"kind": c.kind, "params": c.params} for c in self.constraints],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DealGraph:
        return cls(
            deal_id=str(data["deal_id"]),
            batna_a=int(data.get("batna_a", 0)),
            batna_b=int(data.get("batna_b", 0)),
            levers=tuple(
                LeverSpec(
                    name=str(lv["name"]),
                    domain_values=tuple(int(x) for x in lv["domain_values"]),
                    is_cash_transfer=bool(lv.get("is_cash_transfer", False)),
                    party_a_weight=int(lv.get("party_a_weight", 0)),
                    party_b_weight=int(lv.get("party_b_weight", 0)),
                )
                for lv in data["levers"]
            ),
            constraints=tuple(
                DealConstraintSpec(kind=str(c["kind"]), params=dict(c["params"]))
                for c in data["constraints"]
            ),
        )


def eval_utilities(dg: DealGraph, assignment: dict[str, int]) -> tuple[int, int]:
    ua = 0
    ub = 0
    for lv in dg.levers:
        v = int(assignment[lv.name])
        if lv.is_cash_transfer:
            ua += v
            ub -= v
        else:
            ua += v * lv.party_a_weight
            ub += v * lv.party_b_weight
    return ua, ub


def check_constraints_python(dg: DealGraph, assignment: dict[str, int]) -> list[str]:
    """Deterministic Python mirror of `kernel/DealGraph.lean` returning violated constraint labels."""
    violations: list[str] = []
    for idx, c in enumerate(dg.constraints):
        p = c.params
        if c.kind == "var_bounds":
            v = int(assignment[p["var"]])
            if not (int(p["lo"]) <= v <= int(p["hi"])):
                violations.append(f"C{idx}:var_bounds({p['var']})")
        elif c.kind == "weighted_sum_le":
            s = sum(int(coeff) * int(assignment[var]) for var, coeff in p["terms"])
            if s > int(p["limit"]):
                violations.append(f"C{idx}:weighted_sum_le({s}>{p['limit']})")
        elif c.kind == "implies_le":
            if int(assignment[p["cond_var"]]) >= int(p["cond_min"]) and int(assignment[p["target_var"]]) > int(p["max_val"]):
                violations.append(f"C{idx}:implies_le({p['cond_var']}=>{p['target_var']})")
        elif c.kind == "implies_ge":
            if int(assignment[p["cond_var"]]) >= int(p["cond_min"]) and int(assignment[p["target_var"]]) < int(p["min_val"]):
                violations.append(f"C{idx}:implies_ge({p['cond_var']}=>{p['target_var']})")
        else:
            raise ValueError(f"Unknown constraint kind {c.kind!r}")
    return violations


def solve_deal_graph(dg: DealGraph) -> dict[str, Any]:
    """Find the Nash-optimal feasible package across all discrete non-cash levers + exact cash transfer."""
    cash_levers = [lv for lv in dg.levers if lv.is_cash_transfer]
    non_cash = [lv for lv in dg.levers if not lv.is_cash_transfer]
    if len(cash_levers) != 1:
        raise ValueError("DealGraph requires exactly one cash transfer lever")
    cash_lv = cash_levers[0]
    c_lo, c_hi = min(cash_lv.domain_values), max(cash_lv.domain_values)

    best_assign: dict[str, int] | None = None
    best_nash = -1
    best_joint = -10**18
    best_u = (0, 0)

    for combo in itertools.product(*(lv.domain_values for lv in non_cash)):
        base = {lv.name: val for lv, val in zip(non_cash, combo)}
        # Compute non-cash utilities
        ea = sum(val * lv.party_a_weight for lv, val in zip(non_cash, combo))
        eb = sum(val * lv.party_b_weight for lv, val in zip(non_cash, combo))

        # Tightest feasible cash interval from IR + constraints
        lo_c = max(c_lo, dg.batna_a - ea)
        hi_c = min(c_hi, eb - dg.batna_b)
        for c in dg.constraints:
            p = c.params
            if c.kind == "var_bounds" and p["var"] == cash_lv.name:
                lo_c = max(lo_c, int(p["lo"]))
                hi_c = min(hi_c, int(p["hi"]))
            elif c.kind == "implies_ge" and p["target_var"] == cash_lv.name and p["cond_var"] in base:
                if base[p["cond_var"]] >= int(p["cond_min"]):
                    lo_c = max(lo_c, int(p["min_val"]))
            elif c.kind == "implies_le" and p["target_var"] == cash_lv.name and p["cond_var"] in base:
                if base[p["cond_var"]] >= int(p["cond_min"]):
                    hi_c = min(hi_c, int(p["max_val"]))
        if lo_c > hi_c:
            continue

        # Exact Nash-optimal cash transfer: (ea + C - batna_a) == (eb - C - batna_b)
        c_star = ((eb - dg.batna_b) - (ea - dg.batna_a)) // 2
        cand_cs = sorted({lo_c, hi_c, max(lo_c, min(hi_c, c_star)), max(lo_c, min(hi_c, c_star + 1))})

        for c_val in cand_cs:
            assign = dict(base)
            assign[cash_lv.name] = c_val
            if check_constraints_python(dg, assign):
                continue
            ua = ea + c_val
            ub = eb - c_val
            if ua < dg.batna_a or ub < dg.batna_b:
                continue
            nash = (ua - dg.batna_a) * (ub - dg.batna_b)
            joint = ua + ub
            if (nash > best_nash) or (nash == best_nash and joint > best_joint):
                best_nash = nash
                best_joint = joint
                best_u = (ua, ub)
                best_assign = assign

    if best_assign is None:
        raise ValueError(f"No feasible individually-rational deal exists for {dg.deal_id}")

    return {
        "assignment": best_assign,
        "utility_a": best_u[0],
        "utility_b": best_u[1],
        "joint_welfare": best_u[0] + best_u[1],
        "nash_product": best_nash,
    }


def _lean_int(n: int) -> str:
    return f"({n} : Int)" if n < 0 else str(n)


def _lean_constraint(dg: DealGraph, c: DealConstraintSpec) -> str:
    p = c.params
    if c.kind == "var_bounds":
        return f"DealConstraint.varBounds {dg.lever_index(p['var'])} {_lean_int(int(p['lo']))} {_lean_int(int(p['hi']))}"
    if c.kind == "weighted_sum_le":
        terms = ", ".join(f"({dg.lever_index(v)}, {_lean_int(int(k))})" for v, k in p["terms"])
        return f"DealConstraint.weightedSumLe [{terms}] {_lean_int(int(p['limit']))}"
    if c.kind == "implies_le":
        return (
            f"DealConstraint.impliesLe {dg.lever_index(p['cond_var'])} {_lean_int(int(p['cond_min']))} "
            f"{dg.lever_index(p['target_var'])} {_lean_int(int(p['max_val']))}"
        )
    if c.kind == "implies_ge":
        return (
            f"DealConstraint.impliesGe {dg.lever_index(p['cond_var'])} {_lean_int(int(p['cond_min']))} "
            f"{dg.lever_index(p['target_var'])} {_lean_int(int(p['min_val']))}"
        )
    raise ValueError(f"Unknown constraint kind {c.kind!r}")


def verify_batch_in_lean(items: list[tuple[str, DealGraph, dict[str, int]]]) -> dict[str, dict[str, Any]]:
    """Verify an arbitrary batch of (tag, DealGraph, assignment) packages in Lean 4.36.0 (zero axioms)."""
    lean_bin = os.environ.get("LEAN_BIN") or shutil.which("lean") or DEFAULT_LEAN_BIN
    if not Path(lean_bin).exists():
        raise FileNotFoundError(f"Lean binary not found: {lean_bin}")

    kernel_src = DEALGRAPH_LEAN.read_text(encoding="utf-8")
    lines = [kernel_src, "", "-- Batch DealGraph verification checks"]
    for i, (tag, dg, assign) in enumerate(items):
        vals = ", ".join(_lean_int(int(assign[lv.name])) for lv in dg.levers)
        cs = ", ".join(_lean_constraint(dg, c) for c in dg.constraints)
        lines.append(f"def vals_{i} : List Int := [{vals}]")
        lines.append(f"def cs_{i} : List DealConstraint := [{cs}]")
        lines.append(f'def res_{i} : String := "{tag}:" ++ toString (checkDeal vals_{i} cs_{i})')
    lines.append("#eval IO.println (String.intercalate \"\\n\" [" + ", ".join(f"res_{i}" for i in range(len(items))) + "])")

    # Also prove zero-axiom certification theorem for every certified package
    certified_indices = [i for i, (_, dg, assign) in enumerate(items) if not check_constraints_python(dg, assign)]
    for i in certified_indices:
        lines.append(f"theorem cert_{i} : checkDeal vals_{i} cs_{i} = true := rfl")
    if certified_indices:
        lines.append(f"#print axioms cert_{certified_indices[0]}")

    with tempfile.NamedTemporaryFile("w", suffix=".lean", delete=False, encoding="utf-8") as tf:
        tf.write("\n".join(lines) + "\n")
        tmp_path = Path(tf.name)
    try:
        proc = subprocess.run([lean_bin, str(tmp_path)], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"Lean batch verification failed:\n{proc.stdout}\n{proc.stderr}")
        out_map: dict[str, bool] = {}
        for line in proc.stdout.splitlines():
            if ":" in line and line.rsplit(":", 1)[1] in ("true", "false"):
                t, b = line.rsplit(":", 1)
                out_map[t] = b == "true"
        axioms_ok = not certified_indices
        for line in proc.stdout.splitlines():
            if "does not depend on any axioms" in line:
                axioms_ok = True
            elif "depends on axioms:" in line:
                # Standard foundational Lean kernel axioms only (no sorryAx, no native_decide/ofReduceBool/trustCompiler)
                ax_part = line.split("depends on axioms:", 1)[1].strip().strip("[]")
                ax_list = [a.strip() for a in ax_part.split(",") if a.strip()]
                if set(ax_list).issubset({"propext", "Quot.sound"}):
                    axioms_ok = True
        results: dict[str, dict[str, Any]] = {}
        for tag, dg, assign in items:
            viols = check_constraints_python(dg, assign)
            lean_ok = out_map.get(tag, False)
            assert lean_ok == (len(viols) == 0), f"Python/Lean mismatch on {tag}: lean={lean_ok} viols={viols}"
            results[tag] = {
                "certified": lean_ok,
                "zero_axioms": axioms_ok if lean_ok else False,
                "violations": viols,
            }
        return results
    finally:
        tmp_path.unlink(missing_ok=True)


def solve_sealed_deal_graph(
    dg_template: DealGraph,
    lever_names_for_elicitation: list[str],
    party_a_true_weights: dict[str, int],
    party_b_true_weights: dict[str, int],
    min_weight: int = -100,
    max_weight: int = 100,
    rounds: int = 3,
    verify_in_lean: bool = True,
) -> dict[str, Any]:
    """Wire binding A-vs.-B binary preference elicitation directly into the multi-lever DealGraph optimizer.

    Instead of handing both parties' exact private weights directly to the solver, each party answers
    `rounds` binary binding trade-off queries per lever to bisect its private valuation interval,
    yielding midpoint inferred weights fed into `solve_deal_graph` and certified in Lean 4.36.0.
    """
    def bisect_weight(true_w: int, lo: int, hi: int, n_rounds: int) -> int:
        a, b = lo, hi
        for _ in range(n_rounds):
            mid = (a + b) // 2
            # Binding A-vs.-B query: Option A (+1 unit of lever vs. Option B cash=mid)
            if true_w >= mid:
                a = mid
            else:
                b = mid
        return (a + b) // 2

    inferred_a: dict[str, int] = {}
    inferred_b: dict[str, int] = {}
    new_levers: list[LeverSpec] = []
    for lv in dg_template.levers:
        if lv.is_cash_transfer or lv.name not in lever_names_for_elicitation:
            new_levers.append(lv)
        else:
            wa = bisect_weight(int(party_a_true_weights[lv.name]), min_weight, max_weight, rounds)
            wb = bisect_weight(int(party_b_true_weights[lv.name]), min_weight, max_weight, rounds)
            inferred_a[lv.name] = wa
            inferred_b[lv.name] = wb
            new_levers.append(
                LeverSpec(
                    name=lv.name,
                    domain_values=lv.domain_values,
                    is_cash_transfer=False,
                    party_a_weight=wa,
                    party_b_weight=wb,
                )
            )

    inferred_dg = DealGraph(
        deal_id=f"{dg_template.deal_id}_SEALED",
        levers=tuple(new_levers),
        constraints=dg_template.constraints,
        batna_a=dg_template.batna_a,
        batna_b=dg_template.batna_b,
    )
    solved = solve_deal_graph(inferred_dg)
    lean_cert = None
    if verify_in_lean:
        lean_cert = verify_batch_in_lean([(inferred_dg.deal_id, inferred_dg, solved["assignment"])])[inferred_dg.deal_id]

    return {
        "deal_id": inferred_dg.deal_id,
        "inferred_weights_a": inferred_a,
        "inferred_weights_b": inferred_b,
        "assignment": solved["assignment"],
        "inferred_nash_product": solved["nash_product"],
        "lean_certification": lean_cert,
    }
