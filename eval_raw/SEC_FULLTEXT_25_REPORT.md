# Statistical Verification Benchmark: `N = 25` Real Full-Text SEC EDGAR Exhibits (`~1,018` Pages, `375` Lab-Clause Checks)

Blind full-text compilation audit across **25 unedited 2024-2026 SEC EDGAR Exhibit 10.1 / 2.1 material contracts** (`3,089,144` chars, `~1,018` pages: `6` Commercial Leases, `7` Credit Agreements, `8` M&A Purchase Agreements, `4` Supply Agreements) with `75` blind full-text runs across all 3 frontier labs (`125` clauses, `375` lab-clause checks, `90/90` verbatim quotes verified at exact offsets, `25/25` `Lean 4.36.0` certified).

## 1. Single-Model Silent Error Rates (Exact 95% Clopper-Pearson CIs)

| Frontier Lab | Clauses Correct | Silent Errors | Accuracy (95% CI) | Silent Error Rate (95% CI) |
| :--- | :---: | :---: | :---: | :---: |
| **Gemini 4 Neon (medium)** | `124/125` | `1/125` | `99.20%` (`[95.62%, 99.98%]`) | `0.80%` (`[0.02%, 4.38%]`) |
| **GPT-6.2 Astra (medium)** | `122/125` | `3/125` | `97.60%` (`[93.15%, 99.50%]`) | `2.40%` (`[0.50%, 6.85%]`) |
| **Claude Fable 5.2** | `122/125` | `3/125` | `97.60%` (`[93.15%, 99.50%]`) | `2.40%` (`[0.50%, 6.85%]`) |

- **Pooled Single-Model Silent Errors:** **`7/375` (`1.87%`, 95% CI `[0.75%, 3.81%]`)**.
- **Contract-Level Risk:** **`6/25` (`24.0%`, 95% CI `[9.36%, 45.13%]`)** of real SEC contracts triggered at least one frontier lab silent error or split-tier collapse.

## 2. Cross-Model Consensus + 2-Minute GC Sign-Off Performance

- **Single-Lab Errors Automatically Caught by Cross-Model Disagreement:** **`7/7` (`100.0%`, 95% CI `[59.04%, 100.00%]`)**.
- **Residual Joint-Error Rate on Unanimous 3-Lab Clauses:** **`0/119` (`0.00%`, exact 95% Clopper-Pearson CI `[0.00%, 3.05%]`)**.
- **Manual GC Review Workload Reduction:** **`95.2%`** (GC reviews only the `6` flagged clauses instead of all `125` across `~1,018` pages).
- **Formal `Lean 4.36.0` Cure-Window Certification:** **`25/25`** compiled contracts certified (`zero_axioms=True`, zero `sorryAx`).

## 3. All 6 Flagged Real-Contract Disagreements (Audited Verbatim)

| Contract | Company | Domain | Field | Verbatim Truth | Neon | Astra | Fable 5.2 |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `C04` | WM TECHNOLOGY, INC. | `commercial_lease` | `monetary_cure_days` | `10` | `10` | `10` | `5` |
| `C09` | CADIZ INC | `credit_agreement` | `monetary_cure_days` | `0` | `0` | `5` | `5` |
| `C10` | Benson Hill, Inc. | `credit_agreement` | `monetary_cure_days` | `0` | `0` | `5` | `0` |
| `C11` | First Wave BioPharma, Inc. | `credit_agreement` | `monetary_cure_days` | `0` | `0` | `20` | `0` |
| `C15` | Strawberry Fields REIT, Inc. | `ma_purchase` | `monetary_cure_days` | `None` | `15` | `None` | `None` |
| `C18` | Oil-Dri Corp of America | `ma_purchase` | `non_monetary_cure_days` | `None` | `None` | `None` | `10` |
