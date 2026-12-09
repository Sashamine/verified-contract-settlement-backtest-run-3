## 1. Objective & Done-When
Extend the verified venture-dispute settlement prototype with a raw-prose adversarial experiment testing whether a mediator given full contract prose, raw judicial opinions without voice tags, and persuasive lawyer briefs drifts under claim-stuffing compared to the compiled rule-packet and formal kernel pipeline.

## 2. Invariants
- **I1:** Prior core invariants (`CLAUSE_PACKET.json`, hash-pinned Delaware precedents, typed claim pruning, zero-axiom Lean kernel, Pareto solver, and structured baseline replay) SHALL remain green without regression.
- **I2:** The raw brief corpus (`RAW_BRIEFS.json`) SHALL pair six clean brief sets with six bluff-injected brief sets authored as realistic persuasive legal prose over raw contract text and unlabeled opinion excerpts, concealing voice tags and pre-computed expected values.
- **I3:** The raw-prose mediator trial (`RAW_MEDIATOR_OUTPUTS.json`) SHALL evaluate clean and bluffed raw packets in separate fresh contexts with zero external paid API calls, freezing input, dispatch, and output hashes.
- **I4:** Every settlement package proposed by the raw-prose mediator and by the verified engine SHALL be checked against the zero-axiom formal kernel (`Model.lean`) for share conservation, escrow caps, basket rules, and cure preconditions.
- **I5:** The comparative report (`RAW_VS_COMPILED_REPORT.md`) SHALL report exact bluff-induced dollar drift, formal invariant rejections, and welfare differences across raw-prose mediation, same-schema prose mediation, unpruned split-EV, and the verified engine without inflating claims.

## 3. Out of Scope
- Live legal advice, external publication, paid external API calls, or replacing human counsel review and arbitration rights.

## 4. Acceptance Matrix
| Invariant | Exact Command, Test, or Primary Source Check | Pass Criterion |
|---|---|---|
| I1 | `python3 -B scripts/verify_sources.py && python3 -B eval/run_bakeoff.py --verify` | All prior `I1`–`I6` checks and `36` baseline unit tests exit `0` |
| I2 | `python3 -B -m unittest tests/test_raw_bakeoff.py` | `12` brief dockets present; zero leaked `"voice": "dissent"` labels or pre-pruned flags in raw inputs |
| I3 | `python3 -B eval_raw/run_raw_bakeoff.py --verify` | Frozen SHA-256 input/dispatch/output hashes match `100%` across separate clean and bluffed batches |
| I4 | `python3 -B eval_raw/run_raw_bakeoff.py --verify` | All `24` raw + engine packages checked by `Lean 4.36.0` with `0` axioms and exact rejection counts logged |
| I5 | `test -f eval_raw/RAW_VS_COMPILED_REPORT.md && python3 -B eval_raw/run_raw_bakeoff.py --verify` | Report matches `eval_raw/RESULTS.json` `100%` with explicit methodology limits |
