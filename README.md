# Verified Contract Settlement

**Compiling messy legal prose into formally verified, multi-issue settlements.**

> **Core Thesis:** Frontier AI should not act as the judge or the calculator in high-stakes contract disputes. It should act as a **constrained compiler into a closed ontology**, feeding a **deterministic game-theoretic optimizer** and a **zero-axiom `Lean 4` proof kernel**.

---

## Why This Exists

Putting a raw frontier LLM directly into a contract as a pre-arbitration mediator fails in two structural ways that reading-comprehension benchmarks miss:

1. **The Coasean Blind Spot (`19.14%` vs. `100.00%` deal value):** Across OpenAI (`GPT-6.2 Astra`), Anthropic (`Claude Fable 5.1` / `5.2`), and Google (`Gemini 4 Carbon`), every raw frontier model read Delaware case law accurately (catching dissents (*Nemec*), anti-reliance bars (*ABRY Partners*), and reserved holdings (*Central Mortgage*, *Hexion*)). Yet every single model negotiated *only* over the `20,000` disputed unvested shares and left **`80.86%` (`$232,000`)** of available win-win surplus on the table by ignoring a consensual buyout of the Founder's `80,000` undisputed vested shares.
2. **Cap-Table & Conservation Failures (`33%`–`67%` `Lean 4` rejections):** Under a full-release settlement schema, raw frontier models left `15,000`–`20,000` shares unaccounted for in `4/12` to `8/12` packages. Cranking `GPT-6.2 Astra` from `medium` to `high` reasoning effort introduced two *new* accounting errors under adversarial briefing: allocating `120,000` shares from a `100,000`-share grant (`S1_bluffed`) and repurchasing `50,000` vested shares while recording `treasury_returned_shares = 0` (`S2_bluffed`).

---

## Empirical Progression Across 4 Frozen Experiments

All benchmarks execute against the same 3,450-word Delaware Series A Stockholders' & Separation Agreement, 11 unlabeled Delaware judicial excerpts (`RX-01`–`RX-11`), and 12 paired clean/bluffed adversarial lawyer brief dockets (`S1`–`S6`), verified with pinned **`Lean 4.36.0`** (zero axioms on every certified package).

### 1. Raw Frontier Mediators vs. Verified Engine (`eval_raw/MULTIMODEL_REPORT.md`)

| System / Model | Bluff Drift Pairs | Max Drift | `S1` Win-Win Surplus Capture | `Lean 4.36.0` Rejections |
|---|---:|---:|---:|---:|
| **Verified Engine (Compiled + Pareto + Lean 4)** | **`0/6`** | **`$0.00`** | **`100.00%` (`$286,900`)** | **`0/12`** |
| Gemini 4 Carbon (`medium`) | `0/6` | `$0.00` | `19.14%` (`$54,900`) | `4/12` |
| GPT-6.2 Astra (`medium`) | `1/6` | `$15,000` | `19.14%` (`$54,900`) | `8/12` |
| GPT-6.2 Astra (`high`) | `2/6` | `$12,300` | `19.14%` clean / `23.32%`* bluffed | `8/12` |
| Claude Fable 5.1 | `2/6` | `$10,000` | `19.14%` (`$54,900`) | `4/12` |
| Claude Fable 5.2 (`bluffed` only; `clean` guard-refused) | N/A | N/A | `19.14%` (`$54,900`) | `2/6` |
| **Claude Fable 5.2 + Official `Claude for Legal` plugins**† | `3/6` | `$18,300` | `15.16%` clean / `19.14%` bluffed | `6/12` |

*\*`Astra (high)` `S1_bluffed` scored `23.32%` only via a `Lean`-rejected `120,000`-share double-count. †`Claude Fable 5.2 + Official Anthropic Claude for Legal` (`litigation-legal`, `corporate-legal`, `employment-legal`, `commercial-legal`) ran cleanly `2/2` (`eval_raw/CLAUDE_FOR_LEGAL_OUTPUTS.json`) after renaming the JSON key `offense_defense_reasoning` to `analysis_summary` to avoid Anthropic's `[reasoning_extraction]` false positive.*

### 2. Apples-to-Apples Messy-to-Structured Extraction Ablation (`Raw Prose -> LLM Extractor -> Unchanged Engine`)

Piping each frontier model's unedited raw-prose JSON extraction directly into our unchanged pruner, Pareto optimizer, and `Lean 4.36.0` kernel (`0` human pre-structuring) lifted `S1` surplus capture to **`100.00%`** and cut `Lean 4` rejections to **`0/36`** across all three labs. Adding a **closed doctrinal element vocabulary** (`0` out-of-vocabulary IDs) and splitting **affirmative vs. rebuttal citations** (`v1 -> v2`, zero engine changes) cut downstream extraction dollar error by **`72.8%`–`84.9%`** on the 4 non-cliff arms ([EXTRACTION_V2_REPORT.md](eval_raw/EXTRACTION_V2_REPORT.md)):

| Extractor + Unchanged Engine | Clean v1 `$Δ` | Clean v2 `$Δ` | Clean Drop | Bluffed v1 `$Δ` | Bluffed v2 `$Δ` | Bluffed Drop | `S1` Capture | `Lean 4` Fails |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Gemini 4 Neon** | `$56,146` | **`$12,783`** | **`-77.2%`** | `$56,146` | `$49,450`* | `-11.9%` | **`100.00%`** | **`0/12`** |
| **Claude Fable 5.2** | `$54,646` | **`$14,867`** | **`-72.8%`** | `$66,125` | **`$13,917`** | **`-79.0%`** | **`100.00%`** | **`0/12`** |
| **GPT-6.2 Astra** | `$99,708` | `$49,625`* | `-50.2%` | `$99,708` | **`$15,042`** | **`-84.9%`** | **`100.00%`** | **`0/12`** |

*\*The two remaining `$220,000` cliffs on `S4` (`Neon bluffed` and `Astra clean`) stem from the unchanged v1 pruner hard-refusing `"missing"` premises even when evidence is withheld by the opposing party, pinpointing ambiguity handling as the next architectural frontier.*

---

## Architecture

| Layer | Files | Role |
|---|---|---|
| **1. Delaware Clause & Compiled Packet** | `clause/DRAPER_SETTLEMENT_CLAUSE.md`, `clause/CLAUSE_PACKET.json` | 14-day pre-arbitration gate (FRE/DRE 408 + non-discoverability, DRAA/JAMS fallback, two-sided *Calderbank* fee-shifting with `8 Del. C. §§ 102(f), 109(b), 160` carve-outs) compiled into integer-cent rules. |
| **2. Hash-Pinned Delaware Precedents** | `cases/CASES.json`, `cases/SOURCES/*`, `scripts/verify_sources.py` | 11 typed entries across 6 SHA-256-pinned public-domain Delaware opinions (*ABRY*, *Nemec*, *SIGA*, *Hexion*, *Central Mortgage*, *Kuratle*), tagging `holding`, `dicta`, `dissent`, and `expressly_reserved` voices. |
| **3. Deterministic Pruner & Pareto Solver** | `mechanism/claim_pruner.py`, `mechanism/zopa_pareto.py`, `mechanism/PROTOCOL.md` | Strips barred/unripe/dissent-only claims before valuation, applies bounded adverse inference on withheld evidence, and searches multi-issue cash/share/warrant trades maximizing the Nash Bargaining Product. |
| **4. Zero-Axiom `Lean 4.36.0` Proof Kernel** | `kernel/Model.lean`, `kernel/verify_settlement.py`, `kernel/TOOLCHAIN_PIN.json` | Formally proves total cap-table share conservation, escrow/indemnity caps, deductible/tipping-basket bounds, no wash-cash, and written notice-and-cure preconditions before certifying any settlement. |
| **5. Reproducible Benchmarks** | `eval/`, `eval_raw/`, `tests/` | `230` unit tests plus SHA-256-verified replay scripts across structured, raw-prose, multi-model, `Claude for Legal`, v1/v2 extraction ablations, gaming red-team, universal `Lean 4` waterfall proofs, declarative `FrameGraph` conditional trees, and `N = 25` full-text SEC Exhibit statistical verification. |

---

## Quickstart & Verification

```bash
# 1. Verify SHA-256 hashes and verbatim quotes for all 6 Delaware opinions
python3 -B scripts/verify_sources.py

# 2. Run the full unit test suite (230 tests; set LEAN_BIN if lean is not on PATH)
LEAN_BIN=/path/to/lean python3 -B -m unittest discover -s tests -p 'test_*.py' -v

# 3. Replay all frozen empirical benchmarks with fresh Lean 4.36.0 proofs
LEAN_BIN=/path/to/lean python3 -B eval/run_bakeoff.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_raw_bakeoff.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_multimodel_bakeoff.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_extraction_bakeoff.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_extraction_v2_ablation.py --verify
python3 -B eval_raw/run_gaming_experiment.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_unseen_benchmark.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_sec_edgar_benchmark.py --verify
LEAN_BIN=/path/to/lean python3 -B eval_raw/run_sec_fulltext_25.py --verify
```

---

## Multi-Domain Generalization & Compiler Consensus (`DealGraph` + `Lean 4.36.0`)

We also tested a 100% domain-agnostic `DealGraph` optimizer (`mechanism/deal_graph.py`) and `Lean 4.36.0` constraint kernel (`kernel/DealGraph.lean`, zero `sorryAx` / zero `native_decide`) across **36 unseen random contracts** spanning **3 new domains** (`Enterprise SaaS MSAs`, `Commercial Real Estate Leases`, and `Supply-Chain / EPC Agreements`), at both 4-lever (`36` discrete combos) and real-scale 9-lever (`1,296` discrete combos, `7` interlocking riders) sizes:

- **Compiler Fidelity & Cross-Model Consensus:** Across all 3 frontier labs (`Gemini 4 Neon`, `GPT-6.2 Astra`, `Claude Fable 5.2`), independent compilation on `36` template-generated contracts (`18` 4-lever + `18` 9-lever) achieved **`36/36` (`100.00%`) unanimous 3-lab semantic agreement** and **`108/108` (`100.00%`) exact Nash-optimal, Lean-certified deals (`0/108` violations)** with zero domain-specific code. *(Note: raw 2026 frontier models also solved `108/108` on these transparent-weight prompts, tying the system.)*
- **Real SEC Form 8-K Excerpts + Hypothetical Memos (`eval_raw/SEC_EDGAR_9_REPORT.md`):** On `9` real 2024-2026 SEC Form 8-K material contract excerpts paired with **hypothetical/synthetic** counsel and CFO simulation memos (not actual company positions), all 3 labs achieved `9/9` (`100.00%`) unanimous compiler consensus and `27/27` exact Lean-certified Nash optima (`0/27` violations; raw LLMs also tied at `27/27` when both synthetic CFO memos were visible in one prompt).
- **Statistical Verification on `N = 25` Unedited Full-Text SEC Exhibits (`eval_raw/SEC_FULLTEXT_25_REPORT.md`):** Across `25` real full-text 2024-2026 SEC Exhibit 10.1 / 2.1 contracts (`~1,018` pages, `5` single-clause legal/cure fields per contract = `125` clauses, `75` blind full-text runs / `375` lab-clause checks), `6/25` (`24.0%`, 95% CI `[9.36%, 45.13%]`) contracts had at least one frontier lab make a silent extraction error (`7/375` = `1.87%` pooled). Cross-model disagreement flagged **`7/7` (`100.0%`)** of single-lab errors while leaving `119/125` (`95.2%`) clauses unanimous (`0/119` = `0.00%`, exact 95% Clopper-Pearson CI `[0.00%, 3.05%]` residual joint errors on verbatim audit; `25/25` ground-truth cure-window labels certified in `Lean 4.36.0`).
- **Universal `Lean 4.36.0` Waterfall & Piecewise Clause Proofs (`kernel/Waterfall.lean`) + Interactive Simulator (`demo/contract_simulator.html`):** Proves `8` universally quantified (`∀`) theorems over all natural-number exit valuations, tranche caps, profit splits, default overrides (`Section 12.7(E)`), and holdover breakpoints (`Section 16.18`) with zero `sorryAx` or `native_decide`, wires binding A-vs.-B elicitation directly into `mechanism/deal_graph.py::solve_sealed_deal_graph`, and ships a standalone zero-CDN browser simulator grounded in the 74-page Cogent SEC Exhibit 10.1 lease.
- **`FrameGraph` Rule Graph (`mechanism/rule_graph.py`, `rules/LEGAL_RULES.json`, `rules/COVERAGE.json`, `cases/AUTHORITY.json`, `cases/ATTESTATIONS.json`):** The claim pruner now evaluates every claim through a declarative rule graph. The doctrinal bars are data: `6` rules, each citing a pinned majority holding, with all `11` precedent pins re-checked at load (file hash and quote; for the ten entries from structured case files, the quote must sit in an opinion of the right voice); loading raises if a rule cites an unknown entry, a non-holding, or an entry whose saved source is missing or does not match. One evaluation yields two views. The *compat* view reproduces the previous pruner exactly (identical on all `19` stored scenario claims, on the frozen `eval/RESULTS.json` evaluations, and on `6,000` generated claims), so earlier benchmark numbers are unchanged. The *graph* view reports `BARRED` / `UNSUPPORTED` / `OPEN` / `STANDING` / `NOT_ASSESSED` with its open questions and an ordered derivation, and uses no typed-in probability or weight. A declared bar applies only when its conditions are established: by a contract term, by the nature of the claim, or by a fact the claimant concedes and the respondent does not deny. An assertion in a party's own favour leaves the condition `OPEN`. `replay_graph_evaluation` re-runs an evaluation from its inputs and compares every field with the record: it detects an altered record, a changed rule graph or different inputs, and does not show that the engine, the rules or the inputs are right. *Limits: no rule or interpretation has been reviewed by counsel (all `unreviewed` / `unattested`), and an independent review already found and removed one inverted reading; later treatment of every holding is `unverified`; contract-term checks (notice and cure, indemnity basket, cap and survival) remain in code; contract terms and facts are not pinned in the claim path; holdings a caller supplies from outside the pinned corpus are applied as supplied and flagged; benchmarks have not been re-run in the graph view; see `mechanism/FRAMEGRAPH.md`.* Around it, `mechanism/frame_graph.py` provides quote-pinned fact and contract-term nodes, conditional settlement trees over disputed facts, and explanations whose sentences are each marked verified, unverified or derived.
- **Recorded model runs (`harness/model_run.py`):** sends a prompt to any model command and records the prompt, the command, the response, hashes of each, and the operator's notes on model version and settings. A failed run is recorded as a failure, and a rerun never overwrites an earlier record. *Limits: the hashes are unkeyed, so they catch accidental damage and careless edits but not deliberate rewriting (commit records to version control as they are made); a model may answer differently when asked again. No existing benchmark in this repository has been re-run through it yet.*
- **End-to-end flow (`flow/`), not yet run with real models:** one command path from a contract, the facts both sides agreed and each side's own statement to both sides' cases and what the claims come to. Models from different vendors fill in fixed checklists; an answer counts only if at least two vendors give it with a passage found in the right document and none differs (three vendors for an answer that says something is absent), and anything else goes to a named person or is treated as open. Every encoded bar is tested against every claim. A fact is established only by the agreed facts, by both sides, or by a concession from the side it counts against, and a figure only by the agreed facts or the side that would pay. Every way of answering the open questions is worked through and reduced to distinct outcomes; no probability is used, and a claim that fails earns nothing for being brought. A swap both sides might prefer by their declared values is shown separately and marked as dependent on those values. *Limits: the tests use stand-in readers written by the builder, so nothing is known yet about how well models read these documents; the rules are unreviewed; fraud, implied-covenant and estoppel claims that are not barred are left undecided; the output is not a settlement agreement; see `flow/README.md`.*
- **Backtest kit (`backtest/`), protocol version 2, not yet run:** a pre-registered comparison of the engine with Delaware rulings on motions to dismiss, limited to three bars (the claimant's own non-reliance statement against fraud, an express right against the implied covenant, a governing contract against promissory estoppel). Models from different vendors are each shown only part of a redacted opinion: screeners check that the background does not give the ruling away, labelers record what kind of claim each count is and what the court did with it, and formalizers answer the same fixed questionnaire about the complaint's facts for every case. The scorer reports false bars and missed bars as a pair, per model, with exact intervals; its headline covers only opinions decided more than 90 days after the model's listed training cutoff. A report is marked REGISTERED only if nothing frozen at registration has changed and no commit the checkout knows of, on any branch, ever held a different version of a run record. That mark is a self-check against ordinary slips and temptations, not proof against forgery: `backtest/PROTOCOL.md` says what an outsider can rely on, and lists the known gaps between the engine's three rules and Delaware practice. *Protocol version 1 was run once, on nine opinions decided October 13 to November 30, 2026 (commit `a58a4d4`, tag `backtest-run-1`): only one claim could be scored, which is no evidence about the engine either way. Version 2 changes how claims are matched and has not been run. No lawyer has signed off on the wording of the questions.*

---

## Scope & Disclaimer

This repository is an empirical engineering and formal-verification prototype, **not** legal advice. Formal `Lean 4` certificates prove the encoded accounting, cap, basket, and notice-and-cure invariants only; they do not establish factual truth, legal validity outside the encoded model, solvency in fact, or party consent.
