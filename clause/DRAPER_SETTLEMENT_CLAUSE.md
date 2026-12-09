# Draper Tier-1 AI-Assisted Settlement Clause

**Delaware NVCA-Style Series A Term Sheet / Stockholders' Agreement / Founder Stock Restriction & Employment Dispute Rider**

Packet: `DRAPER-DE-SERIES-A-TIER1-SETTLEMENT` · Version `1.0.0` · Machine-readable twin: `clause/CLAUSE_PACKET.json`

> **Drafting status.** This is a prototype for research and does not constitute legal advice. Delaware counsel must review it before anyone signs it, and should pay particular attention to: (i) whether the Delaware Rapid Arbitration Act's eligibility conditions are met for each signatory; (ii) the interaction with any arbitration or forum-selection provisions in the certificate of incorporation or bylaws; and (iii) any employment-law requirements of the jurisdiction where the Founder works. Nothing in this clause lets software decide a dispute. Every settlement requires the parties to sign it themselves, and each party keeps its arbitration rights.

---

## Section 1. Definitions

1.1 **"Covered Dispute"** means any dispute, claim, or controversy among the Company, the Investors, and the Founder that arises out of or relates to the Series A Term Sheet, the Stock Purchase Agreement, the Stockholders' Agreement, the Founder Stock Restriction Agreement, or the Founder's employment or its termination. Section 9 lists the exclusions.

1.2 **"Settlement Engine"** means the deterministic rule packet in `CLAUSE_PACKET.json`, the precedent corpus in `cases/CASES.json`, and the software that applies them to Typed Claim Trees. The Settlement Engine is a tool for the Settlement Officer. It is not an arbitrator and makes no binding determination.

1.3 **"Settlement Officer"** means one neutral human. The Settlement Officer is a member of the Delaware bar or a JAMS neutral, jointly selected by the parties. If the parties have not agreed within three (3) Business Days of the Dispute Notice, JAMS appoints the Settlement Officer.

1.4 **"Typed Claim Tree"** has the meaning given in Section 4.

1.5 **"Certified Settlement Proposal"** means a written, multi-issue settlement proposal that the Settlement Officer certifies under Section 5.4. It may combine cash, vested-share repurchase, unvested-share acceleration or forfeiture, and warrant or exercise-period extension.

1.6 **"Verified ZOPA"** means the closed interval of settlement values, stated in integer cents, between (a) the Claimant's net-of-fee reservation value and (b) the Respondent's net-of-fee reservation value, as computed by the Settlement Engine from the surviving Typed Claim Trees and certified by the Settlement Officer.

1.7 **"Calderbank Buffer"** means **500 basis points (5.00%)**.

1.8 **"Business Day"** means any day other than a Saturday, Sunday, or day on which banks in Wilmington, Delaware are closed. **"Days"** means calendar days unless stated otherwise.

---

## Section 2. Mandatory Pre-Arbitration Condition Precedent (14-Day Gate)

2.1 **Condition precedent.** A party may commence arbitration or any other proceeding on a Covered Dispute only after it has (a) delivered a written **Dispute Notice** identifying each claim by claim type, and (b) participated in good faith in the Tier-1 settlement process in Sections 3 through 5 for **fourteen (14) days** following delivery of the Dispute Notice (the **"Gate Period"**). Completing the Gate Period is an express condition precedent to the right to arbitrate. The arbitral tribunal shall stay, and shall not dismiss, any proceeding commenced before the Gate Period expires until the Gate Period has run.

2.2 **Tolling.** All statutes of limitation, contractual survival periods (including the 540-day survival period in Section 7.3), and notice deadlines are tolled from delivery of the Dispute Notice until the earlier of (a) the end of the Gate Period plus five (5) Business Days, or (b) written termination of the process by the Settlement Officer.

2.3 **Interim relief.** Section 2.1 does not prevent any party from seeking a temporary restraining order, preliminary injunction, status quo order, or other interim relief from the Delaware Court of Chancery, or from an emergency arbitrator, where that relief is needed to prevent irreparable harm.

2.4 **Arbitration fallback.** If the Covered Dispute is not resolved by the end of the Gate Period, it shall be finally resolved by arbitration under the **Delaware Rapid Arbitration Act, 10 Del. C. § 5801 et seq.** (the "DRAA"), seated in Wilmington, Delaware. The parties intend this Section 2.4 to be an agreement to arbitrate under, and governed by, the DRAA. If a court of competent jurisdiction or the arbitrator determines that the DRAA is unavailable for a particular claim or party (for example, because a statutory eligibility condition is not met), that claim shall instead be resolved by binding arbitration administered by **JAMS** under its Comprehensive Arbitration Rules & Procedures, seated in Wilmington, Delaware and governed by the Federal Arbitration Act, 9 U.S.C. § 1 et seq. For any employment-related claim, JAMS's Employment Arbitration Minimum Standards of Procedural Fairness apply, and the Company bears the arbitration costs those standards require it to bear.

---

## Section 3. Settlement Privilege and Confidentiality (Rule 408)

3.1 **Rule 408 designation.** Every Dispute Notice, Typed Claim Tree, exhibit index, Settlement Engine output, ZOPA computation, Certified Settlement Proposal, and communication made in the Tier-1 process is made **in compromise negotiations** of a disputed claim. It is subject to **Federal Rule of Evidence 408** and **Delaware Uniform Rule of Evidence 408 (D.R.E. 408)**. None of these materials may be offered or received to prove or disprove the validity or amount of a disputed claim, or to impeach by prior inconsistent statement or contradiction, in any later arbitration, court proceeding, or other forum.

3.2 **Contractual confidentiality.** Rule 408 restricts admissibility. It does not by itself prevent discovery or disclosure. Each party therefore separately covenants to keep Tier-1 materials confidential and not to seek discovery of the other side's Tier-1 materials, the Settlement Engine's internal scoring, or the Settlement Officer's notes. This covenant does not apply to disclosures required by law, by court order, or to a party's legal, tax, and financial advisors who are bound by confidentiality, or to the limited use permitted by Section 6.4.

3.3 **Pre-existing evidence.** A document or fact that is independently discoverable does not become privileged merely because it was used as an exhibit in the Tier-1 process. Only the Tier-1 submission itself and its compromise context are protected.

3.4 **No waiver.** Participating in the Tier-1 process does not waive attorney-client privilege, work-product protection, or any claim or defense.

---

## Section 4. Double-Blind Exhibit Submission into Typed Claim Trees

4.1 **Typed claims only.** No party may submit a free-text brief, position paper, or narrative argument to the Settlement Engine. Each claim or defense must be submitted as a **Typed Claim Tree** that contains:
  - (a) one `claim_type` drawn from the closed list in `shared/schema.py` (`VALID_CLAIM_TYPES`);
  - (b) the `cited_entry_ids` of precedent entries in `cases/CASES.json` on which the claim relies;
  - (c) the `required_elements` of the claim, each mapped to one or more factual premises;
  - (d) for each premise, a status of `verified_exhibit`, `stipulated`, `disputed`, `false`, or `missing`, together with an exhibit reference for each `verified_exhibit` premise; and
  - (e) the claimed amounts, stated in integer cents and integer shares.

  Each premise may carry a description of up to 500 characters. Descriptions are for identification only and are not scored.

4.2 **Sealed simultaneous exchange.** Each party submits its Typed Claim Trees and exhibits to the Settlement Officer under seal by **Day 7** of the Gate Period. Neither party sees the other's submission until both have submitted or the deadline has passed. After that point the submissions are exchanged simultaneously. Each party may submit one rebuttal tree per opposing claim, limited to premise-status challenges, by **Day 10**.

4.3 **Blind evaluation.** The Settlement Engine evaluates the Typed Claim Trees with party names, counsel names, and narrative descriptions removed, so the only inputs are typed elements, premise statuses, exhibit hashes, and amounts.

4.4 **Pruning rules.** Before pricing, the Settlement Engine assigns **zero weight** to any claim that:
  - (a) is missing a required element or contractual precondition, including the written-notice-and-cure precondition in Section 6.1 for any Cause-based forfeiture or repurchase;
  - (b) relies only on precedent entries whose `voice` is `dicta`, `dissent`, or `expressly_reserved`;
  - (c) falls within a `bars_claim_types` list of a cited or applicable `holding` entry whose required elements are satisfied on the verified premises. The bars currently covered are:
    - extra-contractual fraud barred by the explicit anti-reliance clause in Section 7.1 (*ABRY Partners*);
    - implied-covenant claims that contradict the express repurchase right in Section 6.2 (*Nemec v. Shrader*);
    - pre-signing term-sheet promises superseded by the integrated definitive agreements (*SIGA v. PharmAthene*);
    - material-adverse-effect excuses based on short-term, non-durational changes (*Hexion v. Huntsman*); and
    - Cause forfeitures where written notice and cure were not given (*Kuratle Contracting*).

4.5 **Adverse inference for withheld exhibits.** If a party controls an exhibit that would establish a premise but fails to produce it, the Settlement Officer may treat that premise as `missing` for that party's claim. The adverse inference is limited to the premise concerned and may not be used to impose any monetary penalty.

---

## Section 5. Settlement Engine Output and Certification

5.1 **Computation.** By **Day 12**, the Settlement Engine computes:
  - (a) the surviving claim weights;
  - (b) each party's net-of-fee reservation value, stated in integer cents;
  - (c) the Verified ZOPA; and
  - (d) one or more multi-issue packages that are Pareto-superior to, or equal to, a cash-only midpoint split.

5.2 **Conservation and caps.** No package may:
  - (a) create or destroy shares or cash;
  - (b) exceed the indemnity cap in Section 7.3;
  - (c) be paid ahead of, or impair, the Series A senior liquidation preference; or
  - (d) require a share repurchase that the Company could not lawfully make under 8 Del. C. § 160.

  Any package that fails a check under clauses (a) through (d) is void and may not be certified.

5.3 **Payment waterfall.** Cash due under a Certified Settlement Proposal is paid in the following order:
  - (i) first, from the dedicated Dispute Escrow;
  - (ii) second, from the Company's general funds, but only to the extent that payment does not cause a breach of the Series A senior liquidation preference covenants or 8 Del. C. §§ 160 and 173; and
  - (iii) any remaining amount is paid in equal monthly installments over no more than twelve (12) months.

  A cash payment owed by the Founder may be set off against any repurchase price owed to the Founder.

5.4 **Certification.** The Settlement Officer reviews the Settlement Engine's output, corrects any error in data entry or arithmetic, and by **Day 13** certifies at most one Certified Settlement Proposal that falls within the Verified ZOPA. The Settlement Officer shall record in writing the value of the Certified Settlement Proposal to each party, stated in integer cents. This recorded value is used to apply Section 8.

5.5 **Acceptance.** Each party must accept or reject the Certified Settlement Proposal in writing by the end of **Day 14**. A party that does not respond is deemed to have rejected it. A settlement binds a party only when that party's authorized signatory signs a written settlement agreement. For the Company, acceptance also requires any board or stockholder approval needed under the certificate of incorporation or the Stockholders' Agreement.

---

## Section 6. Cause, Notice-and-Cure, Repurchase, and Acceleration Rules

6.1 **Written notice and cure as a condition precedent to Cause.** The Company may not terminate the Founder for Cause, and may not exercise any Cause-based forfeiture or repurchase right, unless all of the following have occurred:
  - (a) the Board has delivered to the Founder **written notice** that specifically identifies the acts or omissions alleged to constitute Cause;
  - (b) the Founder has had **fifteen (15) days** after receiving that notice to cure, if the conduct is reasonably capable of cure; and
  - (c) the conduct remains uncured when the 15-day period ends.

  These requirements are express conditions precedent and are to be strictly applied. A termination that does not satisfy them is treated as a termination without Cause for purposes of Sections 6.2 and 6.3. (Precedent: `kuratle-2013-h1-notice-and-cure`. The *Central Mortgage* entry is expressly reserved and is not relied on.)

6.2 **Express repurchase right.** The Company has an express contractual right to repurchase the Founder's shares at the Repurchase Price and on the terms set out in the Founder Stock Restriction Agreement. This right covers Unvested Shares on any termination, and Vested Shares only on a valid termination for Cause under Section 6.1. Neither party may use the implied covenant of good faith and fair dealing to add terms that contradict a clear exercise of this express right. (Precedent: `nemec-2010-h1-express-right`. The dissent in `nemec-2010-x1-jacobs-dissent` is not relied on.)

6.3 **Double-trigger acceleration.** **One hundred percent (100%)** of the Founder's Unvested Shares vest immediately if both of the following occur:
  - (a) a Change of Control; and
  - (b) within the period beginning three (3) months before and ending twelve (12) months after that Change of Control, the Founder is terminated without Cause (including any termination treated as without Cause under Section 6.1) or resigns for Good Reason.

6.4 **Use of Tier-1 materials on Cause.** The Founder's participation in the Tier-1 process is not Cause and is not evidence of Cause. A written notice under Section 6.1 is not a Tier-1 communication, and may be proved in any forum, to the extent it is used only to establish that notice was given.

---

## Section 7. Anti-Reliance, Integration, and Indemnity Limits

7.1 **Explicit anti-reliance.** Each party represents and agrees that, in deciding to enter into the Transaction Documents, it has relied **only** on the representations and warranties expressly set out in those documents. Each party further represents that it has **not relied on any other statement, representation, projection, or omission**, written or oral, including any statement made in a term sheet, pitch deck, data room, or management presentation. Each party irrevocably waives any claim based on such extra-contractual statements, except as Section 9.1(a) provides. (Precedent: `abry-2006-h1-anti-reliance`.)

7.2 **Integration.** The Transaction Documents are the entire agreement of the parties on their subject matter. They supersede every prior term sheet, letter of intent, and understanding, whether written or oral, including any non-binding provision of the Series A Term Sheet. A pre-signing promise that the integrated Transaction Documents govern cannot support a claim for promissory estoppel. (Precedent: `siga-2013-h1-integrated-contract-bars-estoppel`. Under `siga-2013-h2-term-sheet-good-faith`, an express and binding obligation to negotiate in good faith remains enforceable as a contract.)

7.3 **Indemnity basket, cap, and survival.** Indemnification for breaches of representations and warranties is subject to the following limits:
  - (a) a **deductible basket of $50,000** (5,000,000 cents), meaning only losses above $50,000 are recoverable;
  - (b) an aggregate **cap of $500,000** (50,000,000 cents); and
  - (c) a **survival period of 540 days** after the Closing. Claims must be noticed in writing within that period.

7.4 **Material adverse effect.** A party that invokes a Material Adverse Effect condition bears the burden of proving it. A Material Adverse Effect requires an adverse change that is consequential to the Company's long-term earnings power and is durationally significant, measured in years rather than months. A short-term decline in earnings is not enough. (Precedent: `hexion-2008-h1-mae-durational`.)

---

## Section 8. Two-Sided Contractual *Calderbank* Fee-Shifting

8.1 **Rule.** If a party (the **"Rejecting Party"**) rejects a Certified Settlement Proposal that lies within the Verified ZOPA, and the Rejecting Party's **Net Arbitral Outcome** is less favorable to it than the value of the Certified Settlement Proposal to it by more than the **Calderbank Buffer of 500 basis points (5.00%)**, then the Rejecting Party shall reimburse the other party's reasonable arbitration fees and costs. Those fees and costs include reasonable attorneys' fees, arbitrator compensation, and administrative fees **incurred after the date of rejection**. Whether an outcome is "less favorable by more than the buffer" is determined as follows:
  - for a party receiving value: its Net Arbitral Outcome is below **95%** of the certified value to it; and
  - for a party paying value: its Net Arbitral Outcome payment is above **105%** of the certified payment.

8.2 **Two-sided.** Section 8.1 applies equally to the Founder, the Company, and each Investor, whether the party is a claimant or a respondent.

8.3 **Net Arbitral Outcome.** "Net Arbitral Outcome" means:
  - (a) the cash amount of the final award, plus
  - (b) the fair market value of any share-based relief, as determined by the arbitrator, and minus
  - (c) any cash or share value the party is ordered to pay,

  in each case **excluding** fees and costs shifted under this Section 8 and any pre-award interest that accrues after rejection. The arbitrator compares the Net Arbitral Outcome with the certified value recorded under Section 5.4.

8.4 **Limits.** Fees shifted under this Section 8 are limited as follows:
  - (a) the reimbursement shall not exceed the indemnity cap in Section 7.3, which is **$500,000**;
  - (b) the arbitrator alone decides reasonableness and the amount; and
  - (c) the reimbursement is in addition to, and not a substitute for, any fee award available under applicable law.

---

## Section 9. Delaware Public-Policy Carve-Outs

Sections 4.4, 7.1, 7.3, and 8 do not apply to the extent they would operate as follows, and the parties intend those provisions to be enforced to the greatest extent Delaware law permits:

9.1 **(a) Intentional contractual fraud.** They do not limit liability for a party's own intentional false representation made **within** the Transaction Documents, or for a party's actual knowledge that such a representation was false. Neither the cap, the basket, nor exclusive-remedy limits apply to such a claim. (`intentional_contractual_fraud`; *ABRY Partners*, `abry-2006-h2-intentional-contractual-fraud`.)

9.2 **(b) Bad-faith litigation conduct.** They do not limit the arbitrator's or court's power to shift fees under the bad-faith exception to the American Rule. A party that rejects a Certified Settlement Proposal in good faith is not, by that fact alone, acting in bad faith. (`bad_faith_litigation_conduct`.)

9.3 **(c) Non-waivable statutory claims.** They do not waive, shorten, condition, or shift fees on any statutory claim that cannot lawfully be waived or made subject to fee-shifting by contract. Examples include claims under the Delaware Wage Payment and Collection Act, 19 Del. C. ch. 11, the Delaware Discrimination in Employment Act, Title VII, the ADEA, and the FLSA. For any such claim, the statutory fee-shifting rule applies instead of Section 8, and the Gate Period runs only as long as the statute permits. (`non_waivable_statutory_claims`.)

9.4 **(d) Internal corporate claims.** No fee-shifting under Section 8 applies to an "internal corporate claim" within 8 Del. C. § 115 to the extent that 8 Del. C. §§ 102(f) or 109(b), or other Delaware law, would prohibit such fee-shifting. This clause must be placed in the Stockholders' Agreement and the Founder agreements, and **not** in the certificate of incorporation or bylaws. (`internal_corporate_claims_fee_shifting_bar`.)

9.5 **(e) Capital impairment.** No Certified Settlement Proposal or award may require the Company to repurchase shares when its capital is impaired, or when the repurchase would impair its capital, in violation of 8 Del. C. § 160. Any such obligation is deferred until the repurchase becomes lawful. (`capital_impairment_repurchase_limit`.)

9.6 **(f) Fiduciary duties and equity.** Nothing in this clause:
  - eliminates or limits a director's or officer's fiduciary duties except as 8 Del. C. § 102(b)(7) permits;
  - restricts the Court of Chancery's equitable jurisdiction to grant interim relief under Section 2.3; or
  - authorizes enforcement of a penalty or an unconscionable term.

  (`fiduciary_duty_and_equitable_relief_preserved`.)

---

## Section 10. Governing Law; Human Sign-Off

10.1 This clause and every Covered Dispute are governed by the laws of the **State of Delaware**, without regard to conflict-of-laws principles. Arbitrability under Section 2.4 is governed by the DRAA or, for the JAMS fallback, by the Federal Arbitration Act.

10.2 The Settlement Engine's outputs are advisory. No output becomes binding without a written settlement agreement signed by the parties. Except as Section 8 provides for fee-shifting after a rejected certified offer, no party gives up its right to arbitrate by declining a proposal.

---

## Schedule 1. Deterministic Parameters (must equal `CLAUSE_PACKET.json`)

| key | value |
|---|---|
| packet_id | DRAPER-DE-SERIES-A-TIER1-SETTLEMENT |
| version | 1.0.0 |
| governing_law | Delaware |
| confidentiality_regime | FRE_408_AND_DELAWARE_DRE_408 |
| pre_arbitration_gate_days | 14 |
| arbitration_fallback | Delaware Rapid Arbitration Act (10 Del. C. § 5801 et seq.) / JAMS |
| cure_notice_required_for_cause | true |
| cure_window_days | 15 |
| has_explicit_anti_reliance_clause | true |
| has_integration_clause | true |
| express_repurchase_call_right | true |
| double_trigger_acceleration_pct | 100 |
| indemnity_basket_cents | 5000000 |
| indemnity_basket_type | deductible |
| indemnity_cap_cents | 50000000 |
| indemnity_survival_days | 540 |
| calderbank_fee_shifting_enabled | true |
| calderbank_zopa_buffer_bps | 500 |
| delaware_public_policy_carveouts | intentional_contractual_fraud, bad_faith_litigation_conduct, non_waivable_statutory_claims, internal_corporate_claims_fee_shifting_bar, capital_impairment_repurchase_limit, fiduciary_duty_and_equitable_relief_preserved |

## Schedule 2. Precedent Anchors (`cases/CASES.json`)

| Rule | Entry | Voice |
|---|---|---|
| Anti-reliance bars extra-contractual fraud | `abry-2006-h1-anti-reliance` — *ABRY Partners V, L.P. v. F & W Acquisition LLC*, 891 A.2d 1032 (Del. Ch. 2006) | holding |
| Intentional fraud within the contract cannot be contracted away | `abry-2006-h2-intentional-contractual-fraud` | holding |
| Express repurchase right defeats an implied-covenant override | `nemec-2010-h1-express-right` — *Nemec v. Shrader*, 991 A.2d 1120 (Del. 2010) | holding |
| Integrated contract bars promissory estoppel on a term-sheet promise | `siga-2013-h1-integrated-contract-bars-estoppel` — *SIGA Techs., Inc. v. PharmAthene, Inc.*, 67 A.3d 330 (Del. 2013) | holding |
| MAE requires a durationally significant change; invoking party bears a heavy burden | `hexion-2008-h1-mae-durational` — *Hexion Specialty Chems., Inc. v. Huntsman Corp.*, 965 A.2d 715 (Del. Ch. 2008) | holding |
| Written notice and cure before termination | `kuratle-2013-h1-notice-and-cure` — *Kuratle Contracting, Inc. v. Linden Green Condo. Ass'n*, C.A. No. N12C-03-079 MJB (Del. Super. Ct. Nov. 19, 2013) | holding |
| Dissent: an express right is no "green light" for arbitrary exercise | `nemec-2010-x1-jacobs-dissent` | dissent (zero weight) |
| Dicta: seller diligence as a subject for bargaining | `abry-2006-d1-self-investigation` | dicta (zero weight) |
| Reserved: whether notice is a condition precedent (applying New York law) | `central-2011-r1-notice-condition-reserved` — *Central Mortgage Co. v. Morgan Stanley Mortg. Capital Holdings LLC*, 27 A.3d 531 (Del. 2011) | expressly_reserved (zero weight) |
| Reserved: MAE industry-disproportionality carve-out | `hexion-2008-r1-industry-carveout-reserved` | expressly_reserved (zero weight) |

**Note on substitution.** The coordination plan named *ev3, Inc. v. Lesh*, 114 A.3d 527 (Del. 2014) for the term-sheet and integration rule. Volume 114 of A.3d is missing from the Caselaw Access Project static archive (HTTP 404), and the other hosts that were tried returned bot-gate 403 responses, which were not bypassed. *SIGA v. PharmAthene*, a Delaware Supreme Court opinion that also concerns a term sheet marked "Non Binding Terms," is used in its place. *Akorn v. Fresenius*, 198 A.3d 724 (Del. 2018), appears in CAP only as a table affirmance with no opinion text, so *Hexion* supplies the MAE rule.
