# Unseen Multi-Domain DealGraph Scaling Benchmark (`216` Lean-Verified Packages Across 3 Domains & 3 Frontier Labs)

Blind head-to-head comparison across **3 unseen contract domains** (`6` Enterprise SaaS MSAs, `6` Commercial Real Estate Leases, `6` Supply-Chain/EPC Agreements) using a **100% domain-agnostic** optimizer (`mechanism/deal_graph.py`) and `Lean 4.36.0` kernel (`kernel/DealGraph.lean`, zero `sorryAx` / zero `native_decide`).

## 1. Real Commercial Scale (`9` Levers, `1,296` Discrete Combos + Cash, `7` Interlocking Riders, `N = 18`)

| Frontier Lab | Arm 1 Raw: Lean Fails | Arm 2 Compiler+Engine: Lean Fails | Arm 1 Raw: Valid Surplus | Arm 2 Compiler+Engine: Valid Surplus | Arm 1 Raw: Exact Nash Opt | Arm 2 Compiler+Engine: Exact Nash Opt | Exact Paired Nash `p`-value |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Gemini 4 Neon (medium)** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |
| **GPT-6.2 Astra (medium)** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |
| **Claude Fable 5.2** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |

- **Pooled (`N = 54` paired contracts, `108` Lean 4.36.0 checks):**
  - Formal `Lean 4.36.0` constraint violations: **`0/54`** (Raw) vs **`0/54`** (Compiler + Engine), McNemar `p = 1`.
  - Mean valid win-win surplus captured: **`100.00%`** (Raw) vs **`100.00%`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
  - Exact Nash-optimal packages found: **`54/54`** (Raw) vs **`54/54`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
- **Cross-Model Compiler Consensus:** All 3 labs unanimously agreed on **`18/18`** semantic DealGraphs (`18/18` matching ground truth exactly).

## 2. Toy-Scale Ceiling Control (`4` Levers, `36` Discrete Combos + Cash, `4` Riders, `N = 18`)

| Frontier Lab | Arm 1 Raw: Lean Fails | Arm 2 Compiler+Engine: Lean Fails | Arm 1 Raw: Valid Surplus | Arm 2 Compiler+Engine: Valid Surplus | Arm 1 Raw: Exact Nash Opt | Arm 2 Compiler+Engine: Exact Nash Opt | Exact Paired Nash `p`-value |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Gemini 4 Neon (medium)** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |
| **GPT-6.2 Astra (medium)** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |
| **Claude Fable 5.2** | `0/18` | `0/18` | `100.00%` | `100.00%` | `18/18` | `18/18` | `p = 1` (0W/0L) |

- **Pooled (`N = 54` paired contracts, `108` Lean 4.36.0 checks):**
  - Formal `Lean 4.36.0` constraint violations: **`0/54`** (Raw) vs **`0/54`** (Compiler + Engine), McNemar `p = 1`.
  - Mean valid win-win surplus captured: **`100.00%`** (Raw) vs **`100.00%`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
  - Exact Nash-optimal packages found: **`54/54`** (Raw) vs **`54/54`** (Compiler + Engine), paired sign test `p = 1` (`0W/0L`).
- **Cross-Model Compiler Consensus:** All 3 labs unanimously agreed on **`18/18`** semantic DealGraphs (`18/18` matching ground truth exactly).
