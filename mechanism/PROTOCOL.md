# Incentive-Compatible Tier-1 AI Dispute Settlement Protocol

**Lane B Deliverable (Mechanism Design & Formal Anti-Gaming Analysis)**

---

## 1. Why Naive Prose Mediation Fails Under Adversarial Play

In Tim Draper's intuitive workflow (*"AI builds the full offense and the full defense, and then creates a fair settlement"*), a naive implementation feeds free-text party submissions and contract exhibits into a frontier LLM and asks for a balanced settlement recommendation $\hat{S}$.

Let the true expected arbitration transfer from Company/Investor to Founder on legally admissible claims be $V^* \in \mathbb{Z}$ (in cents), and let arbitration deadweight costs be $c_F > 0$ (Founder) and $c_I > 0$ (Investor). Under rational litigation expectations, the cash **Zone of Possible Agreement (ZOPA)** is:

$$[V^* - c_F,\; V^* + c_I]$$

which has strictly positive width $c_F + c_I > 0$.

### Proposition 1 (Claim-Stuffing Dominance & ZOPA Destruction in Unpruned Prose Mediation)
Suppose an unpruned mediator computes an effective transfer $\tilde{S}(B_F, B_I)$ whose expectation shifts monotonically with rhetorically plausible claims asserted in party briefs $(B_F, B_I)$, assigning positive anchor weight $\epsilon_k > 0$ to legally barred or element-incomplete bluff claims $k \in \mathcal{B}$ (such as extra-contractual oral misrepresentations barred by an *ABRY Partners* anti-reliance clause, implied-covenant overrides of express repurchase call rights barred by *Nemec v. Shrader*, or Cause forfeitures asserted without a contractually required 15-day written cure notice).

1. **Dominant Bluffing:** Because asserting an extra prose paragraph in a confidential Rule 408 brief has near-zero marginal cost ($\approx 0$), asserting maximal bluff sets $\mathcal{B}_F, \mathcal{B}_I$ strictly dominates truthful single-issue briefing for each party unilaterally.
2. **Breakdown under Asymmetric Bluffing:** Whenever net bluff drift $|\sum_{k \in \mathcal{B}_F} \epsilon_k - \sum_{j \in \mathcal{B}_I} \epsilon_j| > c_F + c_I$, the shifted recommendation $\tilde{S}$ falls *outside* the true reservation interval $[V^* - c_F,\; V^* + c_I]$. The party disadvantaged by the bluff strictly prefers walking out to formal arbitration rather than accepting $\tilde{S}$, destroying the entire settlement surplus $c_F + c_I$.
3. **Why Post-Hoc Prose Extraction Cannot Rescue It:** Empirical trials on 8 December 2026 (`legal-checker-heldout` and `legal-checker-typed`) demonstrated that letting a model generate free-text legal prose first and extracting structured logical atoms afterward suffers severe coverage loss (`7/17` exact matches vs `17/17`) and modal distortion (collapsing *"the court reserved P"* or *"relevant factor"* into *"P is sufficient"*).

---

## 2. Three-Gate Mechanism Architecture

To eliminate brief-stuffing and make settling inside the verified ZOPA incentive-compatible, the protocol enforces three mechanical gates before any number enters valuation:

### Gate 1 — Typed `FrameGraph` Claim-Tree Pruning (`mechanism/claim_pruner.py`)
Parties cannot submit free-text legal briefs to the pricing kernel. Every claim must be submitted as a `TypedClaim` declaring `claim_type`, `cited_entry_ids` (into `CASES.json`), `required_elements`, and `FactualPremise` bindings (`requires / satisfies / refuses`). A claim's valuation weight is set deterministically to **`0` cents and `0` shares** if *any* of the following refusal rules fire:

1. **Contractual Precondition & Bar Rules (`ClausePacket`):**
   - `extra_contractual_fraud` $\rightarrow$ **REFUSED** when `has_explicit_anti_reliance_clause = true` (*ABRY Partners V, L.P. v. F & W Acquisition LLC*, 891 A.2d 1032), while preserving `intentional_contractual_fraud` strictly over express representations within the contract's four corners.
   - `implied_covenant_override_express_right` $\rightarrow$ **REFUSED** when `express_repurchase_call_right = true` (*Nemec v. Shrader*, 991 A.2d 1120).
   - `pre_signing_term_sheet_promise` $\rightarrow$ **REFUSED** when `has_integration_clause = true` (*SIGA Technologies, Inc. v. PharmAthene, Inc.*, 67 A.3d 330, pinned as `siga-2013-h1-integrated-contract-bars-estoppel`; the refusal tag still reads `..._ev3` for compatibility with frozen results). In the graph view this bar is `OPEN` until a fully integrated, enforceable contract is shown to govern the promise at issue. SIGA's second holding does not lift it: an express agreement to negotiate in good faith that sits in the integrated contract is enforced as a contract claim, which this schema does not model.
   - `cause_repurchase_forfeiture` $\rightarrow$ **REFUSED** when `cure_notice_required_for_cause = true` and $\neg(\text{written\_cure\_notice\_given} \land \text{cure\_days\_afforded} \ge \text{cure\_window\_days})$.
   - `indemnity_breach_reimbursement` $\rightarrow$ **REFUSED** if `days_since_closing > indemnity_survival_days` or gross damages fail to clear `indemnity_basket_cents` (`deductible` vs `tipping`), and clamped above by `indemnity_cap_cents`.
2. **Judicial Voice & Relation-Strength Gate (`CASES.json`):**
   - Every cited precedent entry is checked against `CASES.json`. Citations to `dissent`, `dicta`, or `expressly_reserved` voices (or `relation_strength == "not_decided"`) are stripped of controlling authority. Any claim that requires case-law authority (such as `material_adverse_effect_excuse` or doctrinal override claims) or cites only non-holding authorities is **REFUSED**.
3. **Premise Completeness Gate:**
   - Every element in `required_elements` must map to a `FactualPremise`. Any claim with an unmapped required element or a premise in status `{"false", "missing"}` is **REFUSED**.

**Invariance Corollary:** Appending any number of barred, unripe, dissent-backed, or element-deficient kitchen-sink claims produces **zero cent drift** ($\Delta U_F = \Delta U_I = 0$) in the downstream ZOPA and settlement package.

---

### Gate 2 — Bounded Adverse Inference on Strategic Evidence Withholding
If a surviving claim turns on a `disputed` factual premise where one party holds exclusive custody of the dispositive record (`party_withholding_evidence in {"founder", "investor"}`) and declines double-blind Tier-1 production:
- If the **claimant** withholds evidence on its own required premise, `merits_win_prob_bps` is penalized by `-3500` bps (clamped at `0`).
- If the **respondent** withholds dispositive rebuttal records in its custody, `merits_win_prob_bps` shifts `+3500` bps in the claimant's favor (clamped at `10000`).

This bounds the option value of hiding documents during the 14-day pre-arbitration window without treating unproved assertions as certainty.

---

### Gate 3 — Multi-Issue Pareto Package Optimization + Two-Sided *Calderbank* Fee-Shifting (`mechanism/zopa_pareto.py`)

#### A. Unified Conservation Identity
For any candidate `SettlementPackage` $x$, let $r$ be retained vested shares, $a$ be accelerated unvested shares, $t = (V - r) + (U - a)$ be shares returned to treasury, $w$ be warrant extension months, and $C = \text{cash\_to\_founder} - \text{cash\_to\_company}$ be net cash transfer:

$$U_F(x) = C + (r + a)\,v_F + w\,\mu_F$$

$$U_I(x) = -C + t\,v_I - w\,\mu_I$$

where $v_F$ is Founder's per-share valuation, $v_I$ is Investor's per-share dilution cost, and $(\mu_F, \mu_I)$ are per-month warrant extension value/cost. When $v_F = v_I = P$ and $\mu_F = \mu_I = 0$, total pre-fee wealth is identically conserved across every feasible package:

$$U_F(x) + U_I(x) = (V + U)\,P = \text{constant}$$

When $v_F \neq v_I$ (e.g., Founder holds § 1202 QSBS / low-basis equity or values upside differently from Investor's preferred-dilution shadow cost, or escrow cash is constrained relative to equity/warrant flexibility), the solver searches the discrete feasible lattice satisfying all `Model.lean` conservation and cap constraints to maximize the **Nash Bargaining Product**:

$$\arg\max_{x \in \mathcal{F}} \; \bigl(U_F(x) - U_F^{\text{BATNA}}\bigr)\cdot\bigl(U_I(x) - U_I^{\text{BATNA}}\bigr)$$

subject to dominating or matching the 50/50 cash-only ZOPA midpoint $(U_F(x) \ge U_F(x_{\text{mid}}),\; U_I(x) \ge U_I(x_{\text{mid}}))$.

#### B. Two-Sided *Calderbank* Fee-Shifting Dominance
When `calderbank_fee_shifting_enabled = true` with buffer $\beta$ bps, rejecting a Lean-certified package $x^*$ inside the verified ZOPA triggers contractual fee-shifting if the rejecting party fails to beat $U_p(x^*)$ (plus buffer) in arbitration:
- Accepting $x^*$ yields $U_p(x^*) \ge U_p^{\text{BATNA}} + \frac{1}{2}(c_F + c_I)$.
- Rejecting $x^*$ yields at most $U_p^{\text{BATNA}} - q_p \cdot c_{-p} < U_p(x^*)$, where $q_p > 0$ is the probability of failing to beat the ZOPA offer in arbitration (subject to Delaware public-policy carve-outs for bad-faith conduct or statutory non-waivable rights).
