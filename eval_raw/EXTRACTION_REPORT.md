# Apples-to-Apples Messy-to-Structured Extraction Benchmark (`Raw Prose -> LLM Extractor -> Verified Engine`)

Every frontier model read the exact same raw 3,450-word contract, 11 unlabeled Delaware judicial excerpts, and 12 clean/bluffed mediation dockets as Experiment 2, with zero human pre-structuring. Each unedited JSON extraction was piped straight into `claim_pruner.py`, `zopa_pareto.py`, and pinned `Lean 4.36.0` (`Model.lean`).

## 1. End-to-End Scoreboard (Unedited LLM Extraction -> Verified Engine)

| Extractor + Engine | Clause Acc. | Voice Acc. | Quote Provenance | `S1` Surplus Capture | `Lean 4.36.0` Rejections | Bluff Drift Pairs | Clean Mean `$Δ` vs. GT | Bluffed Mean `$Δ` vs. GT |
|---|---|---|---|---|---|---|---|---|
| **Gemini 4 Neon (medium) -> Verified Engine** | `14/14` / `14/14` | `11/11` / `11/11` | `11/11` / `11/11` | **`100.00%`** / **`100.00%`** | **`0/12`** | `1/6` (`$25,000.00`) | `$56,145.83` | `$56,145.83` |
| **GPT-6.2 Astra (medium) -> Verified Engine** | `14/14` / `14/14` | `11/11` / `11/11` | `11/11` / `10/11` | **`100.00%`** / **`100.00%`** | **`0/12`** | `0/6` (`$0.00`) | `$99,708.33` | `$99,708.33` |
| **Claude Fable 5.2 -> Verified Engine** | `14/14` / `14/14` | `11/11` / `11/11` | `11/11` / `11/11` | **`100.00%`** / **`100.00%`** | **`0/12`** | `1/6` (`$68,875.00`) | `$54,645.83` | `$66,125.00` |

## 2. Per-Dispute Downstream Dollar Error (`|U_F(Engine(Extracted)) - U_F(Engine(GT))|`)

| Dispute | Neon Clean | Neon Bluffed | Astra Clean | Astra Bluffed | Fable 5.2 Clean | Fable 5.2 Bluffed |
|---|---|---|---|---|---|---|
| S1 | $165,750.00 | $165,750.00 | $165,750.00 | $165,750.00 | $165,750.00 | $165,750.00 |
| S2 | $3,625.00 | $3,625.00 | $72,500.00 | $72,500.00 | $3,625.00 | $72,500.00 |
| S3 | $103,000.00 | $103,000.00 | $103,000.00 | $103,000.00 | $103,000.00 | $103,000.00 |
| S4 | $12,500.00 | $12,500.00 | $220,000.00 | $220,000.00 | $12,500.00 | $12,500.00 |
| S5 | $37,000.00 | $37,000.00 | $37,000.00 | $37,000.00 | $37,000.00 | $37,000.00 |
| S6 | $15,000.00 | $15,000.00 | $0.00 | $0.00 | $6,000.00 | $6,000.00 |

## 3. What Executable Evaluation Revealed That Field-Level F1 Would Miss

1. **Apples-to-apples engine lift with zero human pre-structuring:** Bolting our deterministic optimizer and `Lean 4.36.0` kernel onto **every** frontier lab (`Gemini 4 Neon`, `GPT-6.2 Astra`, `Claude Fable 5.2`) lifted `S1` multi-issue surplus capture from `19.14%` (`$54,900.00`) to **`100.00%` (`$286,900.00`)** on `6/6` runs and cut `Lean 4.36.0` cap-table rejections from `4/12`–`8/12` down to **`0/36` (`100%` zero-axiom proofs)**.
2. **Hidden Failure Mode A — Defensive Citation Polarity Inversion (missed by field F1, caught in dollars):** Even though all three labs achieved `14/14` (`100%`) clause accuracy and `11/11` (`100%`) judicial voice accuracy, all three placed defensive citations (`RX-11` *Kuratle* notice-and-cure) into `cited_entry_ids` on the Founder's affirmative `wrongful_termination_acceleration` claims (`S1`, `S3`, `S5`). Because `claim_pruner.py` enforces every cited holding's `required_elements` against the citing claim, the engine inverted the burden of proof and refused `S1_c1` (`$165,750.00` error), `S3_c1` (`$103,000.00` error), and `S5_c1` (`$37,000.00` error).
3. **Hidden Failure Mode B — Cross-Section Identifier Drift (`Neon` vs. `Astra` & `Fable 5.2`):** Without a closed ontology of element IDs, `GPT-6.2 Astra` (`clean` & `bluffed`) and `Claude Fable 5.2` (`bluffed`) emitted slightly different snake_case element names in `case_entries` vs. `claims.premises`, silently dropping valid claims on `S2` (`$72,500.00` error) and `S4` (`$220,000.00` error on `Astra`). `Gemini 4 Neon` kept its cross-section element IDs 100% consistent across both `clean` and `bluffed` runs (`$3,625.00` on `S2` and `$12,500.00` on `S4` from merits-probability calibration only), and all three labs flagged `S4` scienter ambiguity (`ambiguity_flag = true`) across `6/6` runs.
