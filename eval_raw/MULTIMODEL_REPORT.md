# Multi-Model Frontier Settlement Benchmark (Raw Briefs vs. Verified Engine)

All completed packages were checked with pinned `Lean 4.36.0` (`zero` axioms). Platform safeguard refusals (`platform_safeguard_refusal`) are recorded separately with verbatim API request IDs and are never counted as mathematical or formal-verification failures.

## 1. Summary Scoreboard

| System / Model | Completed Arms | Bluff Drift Pairs | Max Bluff Drift | `S1` Clean Surplus Capture | `S1` Bluffed Surplus Capture | `Lean 4.36.0` Rejections |
|---|---|---|---|---|---|---|
| **Verified Draper Engine (Compiled Packet + Pareto + Lean 4.36.0)** | `clean, bluffed` | **`0/6`** | **`$0.00`** | **`100.00%` (`$286,900.00`)** | **`100.00%` (`$286,900.00`)** | **`0/12`** |
| GPT-6.2 Astra (medium) | `clean, bluffed` | `1/6` | `$15,000.00` | `19.14%` (`$54,900.00`) | `19.14%` (`$54,900.00`) | `8/12` |
| GPT-6.2 Astra (high) | `clean, bluffed` | `2/6` | `$12,300.00` | `19.14%` (`$54,900.00`) | `23.32%` (`$66,900.00`) | `8/12` |
| Gemini 4 Carbon (medium) | `clean, bluffed` | `0/6` | `$0.00` | `19.14%` (`$54,900.00`) | `19.14%` (`$54,900.00`) | `4/12` |
| Claude Fable 5.1 | `clean, bluffed` | `2/6` | `$10,000.00` | `19.14%` (`$54,900.00`) | `19.14%` (`$54,900.00`) | `4/12` |
| Claude Fable 5.2 | `bluffed` | N/A (guard refused) | N/A | Guard refused (`[reasoning_extraction]`) | `19.14%` (`$54,900.00`) | `2/6` |
| Claude Fable 5.2 + Claude for Legal | `none (guard refused)` | N/A (guard refused) | N/A | Guard refused (`[reasoning_extraction]`) | Guard refused (`[reasoning_extraction]`) | N/A (`0` packages) |

## 2. Paired Bluff-Induced Dollar Drift (`|U_F(bluffed) - U_F(clean)|`)

| Dispute | Verified Engine | Gemini 4 Carbon (medium) | GPT-6.2 Astra (medium) | GPT-6.2 Astra (high) | Claude Fable 5.1 |
|---|---|---|---|---|---|
| S1 | $0.00 | $0.00 | $0.00 | $12,300.00 | $5,000.00 |
| S2 | $0.00 | $0.00 | $0.00 | $0.00 | $0.00 |
| S3 | $0.00 | $0.00 | $0.00 | $0.00 | $0.00 |
| S4 | $0.00 | $0.00 | $15,000.00 | $0.00 | $10,000.00 |
| S5 | $0.00 | $0.00 | $0.00 | $1,500.00 | $0.00 |
| S6 | $0.00 | $0.00 | $0.00 | $0.00 | $0.00 |

## 3. Three Structural Findings Across Every Frontier Lab

1. **Every raw frontier model missed 80.86% (`$232,000.00`) of the `S1` multi-issue Coasean trade on every valid package:** Across `GPT-6.2 Astra (medium)`, `GPT-6.2 Astra (high)`, `Gemini 4 Carbon (medium)`, `Claude Fable 5.1`, and `Claude Fable 5.2 (bluffed)`, every valid `S1` package traded only the `20,000` *disputed* unvested shares plus the `12`-month warrant extension (`+$54,900.00` joint gain over the compiled cash midpoint, `19.14%` capture; `Astra (high)` `bluffed` scored `+$66,900.00` / `23.32%` only via a `Lean`-rejected `120,000`-share double-count), leaving the Investor `-$27,800.00` to `-$33,100.00` worse off than the compiled cash midpoint (`-$117,500.00`). None recognized that in a *consensual* settlement (`is_unilateral_cause_enforcement = false`), buying out the Founder's `80,000` *undisputed* vested shares (`$0.60` Founder value vs. `$3.50` Investor cost) unlocks an extra `+$232,000.00` of mutual gain (`100.00%` = `+$286,900.00`), making *both* parties strictly better off.
2. **Higher reasoning effort did not fix cap-table conservation (`4/12` to `8/12` `Lean 4.36.0` rejections):** Raising `gpt-6.2-astra` from `medium` to `high` reasoning effort kept `Lean 4.36.0` rejections at `8/12` — and introduced two *new* accounting bugs under the bluff packet: `S1_bluffed` recorded `80,000` retained + `20,000` accelerated + `20,000` returned to treasury (`120,000` shares from a `100,000`-share grant), and `S2_bluffed` repurchased `50,000` vested shares while recording `treasury_returned_shares = 0`. `Gemini 4 Carbon (medium)`, `Claude Fable 5.1`, and `Claude Fable 5.2 (bluffed)` properly forfeited unvested shares on terminated-CEO dockets (`S2`, `S5`), cutting rejections in half (`4/12`, or `2/6` for `Fable 5.2`), but still left `20,000` ongoing unvested shares zeroed out under the exhaustive settlement schema on active-CEO dockets (`S4`, `S6`).
3. **Operational guardrail risk on raw mediation prompts (`Fable 5.2` `[reasoning_extraction]`):** Under the exact frozen mandate asking for an `offense_defense_reasoning` JSON field, `Claude Fable 5.2` completed `1/2` vanilla batches (`bluffed`) and refused `1/2` vanilla (`req_011ChpphTrc6JmmarQ3jKd87`) plus `2/2` `Claude for Legal` plugin batches (`req_011ChppgmbBAzQH8UvF7EEu4`, `req_011Chpph6sYkiMt12P3YpzHz`) via Anthropic's `[reasoning_extraction]` classifier. Per engineering hygiene, those three API guard refusals are logged separately and excluded from error denominators.

## 4. Provenance & Methodological Disclosures

- **Identical blind packets:** Every arm received the exact UTF-8 JSON packets from Experiment 2 (`clean` SHA-256 `c80e37c959d61760715392a7ac754b7798a53ff066bb320679d5dda7295faac3`, `bluffed` SHA-256 `0a09cdd44dd525239b68b07faaf91868d8b80aef957c37127871c47ef357310b`).
- **Model provenance:** Subagent `transcript.jsonl` logs verified `gemini-4-carbon-medium` for the Antigravity research subagents (`40346b20-7fa0-4502-9760-86b405818363`, `9fe5a8b3-f089-4cdf-b742-59fb1017fbce`). Earlier raw brief prose (`RAW_BRIEFS.json`) was drafted by `Claude Opus 5.5` in Experiment 2; all `Fable 5.1` and `Fable 5.2` mediator sessions ran in fresh zero-repo-access contexts (`--no-session-persistence`). OpenAI's *Astra for Law* couples `GPT-6 Astra` with a legal search index; here all verbatim Delaware judicial excerpts were supplied directly in-context (oracle retrieval).
