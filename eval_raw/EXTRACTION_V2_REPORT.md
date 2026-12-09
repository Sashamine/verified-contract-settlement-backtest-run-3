# Controlled Schema Ablation: Open-Vocabulary (v1) vs. Closed-Ontology + Polarity (v2)

All six v2 extractions ran on the exact same raw contract, unlabeled opinion excerpts, and raw briefs with **zero** changes to `claim_pruner.py`, `zopa_pareto.py`, or `Model.lean`.

## 1. v1 -> v2 Downstream Dollar Error Collapse

| Extractor + Unchanged Engine | Clean v1 `$Δ` | Clean v2 `$Δ` | Clean Drop | Bluffed v1 `$Δ` | Bluffed v2 `$Δ` | Bluffed Drop | Bluff Drift Pairs (Max) | `S1` Capture | `Lean 4.36.0` Fails | OOV IDs |
|---|---|---|---|---|---|---|---|---|---|---|
| **Gemini 4 Neon (medium) -> Engine** | `$56,145.83` | **`$12,783.33`** | **`-77.2%`** | `$56,145.83` | **`$49,450.00`** | **`-11.9%`** | `1/6` (`$220,000.00`) | **`100.00%`** / **`100.00%`** | **`0/12`** | `0` / `0` |
| **GPT-6.2 Astra (medium) -> Engine** | `$99,708.33` | **`$49,625.00`** | **`-50.2%`** | `$99,708.33` | **`$15,041.67`** | **`-84.9%`** | `1/6` (`$207,500.00`) | **`100.00%`** / **`100.00%`** | **`0/12`** | `0` / `0` |
| **Claude Fable 5.2 -> Engine** | `$54,645.83` | **`$14,866.67`** | **`-72.8%`** | `$66,125.00` | **`$13,916.67`** | **`-79.0%`** | `5/6` (`$25,000.00`) | **`100.00%`** / **`100.00%`** | **`0/12`** | `0` / `0` |

## 2. Per-Dispute v2 Downstream Dollar Error (`|U_F(Engine(Extracted_v2)) - U_F(Engine(GT))|`)

| Dispute | Neon Clean | Neon Bluffed | Astra Clean | Astra Bluffed | Fable 5.2 Clean | Fable 5.2 Bluffed |
|---|---|---|---|---|---|---|
| S1 | $44,200.00 | $44,200.00 | $55,250.00 | $55,250.00 | $44,200.00 | $44,200.00 |
| S2 | $3,625.00 | $3,625.00 | $0.00 | $0.00 | $3,625.00 | $5,800.00 |
| S3 | $6,000.00 | $6,000.00 | $12,000.00 | $12,000.00 | $6,000.00 | $3,600.00 |
| S4 | $0.00 | $220,000.00 | $220,000.00 | $12,500.00 | $12,500.00 | $12,500.00 |
| S5 | $7,875.00 | $7,875.00 | $10,500.00 | $10,500.00 | $7,875.00 | $8,400.00 |
| S6 | $15,000.00 | $15,000.00 | $0.00 | $0.00 | $15,000.00 | $9,000.00 |

## 3. Key Findings

1. **Closed ontology + citation polarity reduced mean extraction error on `6/6` arms (`-11.9%` to `-84.9%`, and `-72.8%` to `-84.9%` on the 4 arms without an `S4` `"missing"`-premise cliff):** `Gemini 4 Neon` (`clean`) dropped from `$56,145.83` to `$12,783.33` (`-77.2%`, exact `$0.00` on `S4`); `Claude Fable 5.2` dropped from `$54,645.83` to `$14,866.67` (`-72.8%` clean) and `$66,125.00` to `$13,916.67` (`-79.0%` bluffed); `GPT-6.2 Astra` dropped from `$99,708.33` to `$49,625.00` (`-50.2%` clean) and `$99,708.33` to `$15,041.67` (`-84.9%` bluffed, exact `$0.00` on `S2` and `S6`). All `36/36` packages passed `Lean 4.36.0` (`0` rejections), `0` out-of-vocabulary element IDs appeared, and all `6/6` `S1` runs captured `100.00%` of win-win deal value.
2. **Two distinct `"missing"`-premise cliffs on `S4` (`$220,000.00`):** Because the unchanged v1 pruner hard-refuses any `"missing"` premise, two arms dropped `S4_c1` for different reasons: `Neon` (`bluffed`) marked the withheld March 30 side-letter (`seller_actual_knowledge_scienter`, `party_withholding_evidence = "investor"`) as `"missing"` rather than `"disputed"`, whereas `Astra` (`clean`) marked `seller_actual_knowledge_scienter` as `"disputed"` but attached an extra `justifiable_reliance` premise with `status = "missing"` (`party_withholding_evidence = null`).
