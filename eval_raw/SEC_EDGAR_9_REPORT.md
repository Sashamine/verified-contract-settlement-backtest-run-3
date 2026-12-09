# Real SEC EDGAR Form 8-K Excerpts + Hypothetical Negotiation Simulation (`N = 9` Filings, `54` Lean-Verified Packages)

> **IMPORTANT DISCLOSURE:** Each case below embeds a real 2024-2026 SEC Form 8-K disclosure excerpt paired with **HYPOTHETICAL / SYNTHETIC opposing-counsel and CFO negotiation memos** authored strictly for benchmark simulation. These hypothetical memos do **not** represent actual internal positions, walk-away numbers, or disputes of any named company.

Blind head-to-head test on **9 real 2024–2026 SEC Form 8-K material contracts** (`3` Commercial Leases, `3` M&A Purchase Agreements, `3` Supply/Manufacturing Agreements) paired with hypothetical opposing-counsel bluffs, synthetic CFO memos, and buried lender/board covenants written in legal prose (zero pre-printed weighted-sum algebra or utility tables).

## Headline Results (All 3 Frontier Labs)

| Frontier Lab | Arm 1 Raw: Lean Fails | Arm 2 Compiler+Engine: Lean Fails | Arm 1 Raw: Valid Surplus | Arm 2 Compiler+Engine: Valid Surplus | Arm 1 Raw: Exact Nash Opt | Arm 2 Compiler+Engine: Exact Nash Opt | Exact Paired Nash `p`-value |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Gemini 4 Neon (medium)** | `0/9` | `0/9` | `100.00%` | `100.00%` | `9/9` | `9/9` | `p = 1` (0W/0L) |
| **GPT-6.2 Astra (medium)** | `0/9` | `0/9` | `100.00%` | `100.00%` | `9/9` | `9/9` | `p = 1` (0W/0L) |
| **Claude Fable 5.2** | `0/9` | `0/9` | `100.00%` | `100.00%` | `9/9` | `9/9` | `p = 1` (0W/0L) |

- **Pooled (`N = 27` paired real SEC contracts, `54` Lean 4.36.0 checks, `6` SHA-256 session receipts):**
  - Formal `Lean 4.36.0` constraint violations: **`0/27`** (Raw) vs **`0/27`** (Compiler + Engine), McNemar `p = 1`.
  - Mean valid win-win surplus captured: **`100.00%`** (Raw) vs **`100.00%`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
  - Exact Nash-optimal packages found: **`27/27`** (Raw) vs **`27/27`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
- **Cross-Model Compiler Consensus:** All 3 labs unanimously agreed on **`9/9`** semantic DealGraphs (`9/9` matching ground truth exactly).

## Grounded SEC Form 8-K Filings Tested

| Case | Domain | Company | Filed | SEC Accession Number |
| :--- | :--- | :--- | :--- | :--- |
| `SEC01` | `commercial_lease` | Cogent Biosciences, Inc. | `2025-09-11` | `0001193125-25-201353` |
| `SEC02` | `commercial_lease` | Playboy, Inc. | `2026-05-15` | `0001628280-26-035592` |
| `SEC03` | `commercial_lease` | GSI TECHNOLOGY INC | `2024-06-11` | `0001104659-24-070374` |
| `SEC04` | `ma_purchase` | Bakkt Holdings, Inc. | `2025-10-01` | `0001628280-25-043317` |
| `SEC05` | `ma_purchase` | Data Storage Corp | `2025-09-16` | `0001731122-25-001268` |
| `SEC06` | `ma_purchase` | ARTIVION, INC. | `2026-05-18` | `0001628280-26-035798` |
| `SEC07` | `supply_agreement` | Viking Therapeutics, Inc. | `2025-03-11` | `0000950170-25-036820` |
| `SEC08` | `supply_agreement` | UFP TECHNOLOGIES INC | `2026-02-24` | `0001628280-26-011154` |
| `SEC09` | `supply_agreement` | Gevo, Inc. | `2025-04-09` | `0001104659-25-033249` |
