# FrameGraph rule graph

How a claim is evaluated, what the result means, and what has not been done yet.

## What changed

The claim pruner used to contain its doctrinal bars as Python `if` statements, one of which named a
case that is not in the corpus. Those bars are now data. Every claim goes through
`mechanism/rule_graph.py`, which reads:

| File | What it holds |
| :--- | :--- |
| `rules/LEGAL_RULES.json` | The rules. Each cites a majority holding in `cases/CASES.json`. A bar lists the conditions under which it applies. Also the list of claim types that must cite a controlling holding. |
| `rules/COVERAGE.json` | What the graph has been taught, per claim type. |
| `cases/AUTHORITY.json` | Court level and weight of each entry, and whether anyone has checked later treatment. |
| `cases/ATTESTATIONS.json` | Who has confirmed that an entry's encoded meaning follows from its quote. Empty today. |

Loading raises before anything is evaluated if a rule cites an unknown entry, a dissent, dicta, a
reserved question, or an entry whose saved opinion is missing, does not hash correctly, or does not
contain the quote in the right opinion. Ten entries come from structured case files that label each
opinion, so a majority quote cannot pass as a dissent or the reverse. One entry comes from a PDF
of a single trial-court opinion: its quote is read from an extracted-text sidecar, which must match
the hash recorded for it in `cases/SOURCES/MANIFEST.json`, and it has no separate voice check. The manifest is a file in the repository like any other: these
checks catch drift and careless edits, not someone who rewrites the sources and the hashes
together. Loading also raises if `cases/AUTHORITY.json` gives weight to a non-holding.

### What is still code, not data

- **Contract-term checks.** Notice and cure before a cause termination, and the indemnity basket,
  cap and survival period, are computed in code from the clause packet.
- **The structural checks on a submission.** Valid claimant and claim type, citations that
  resolve, required elements mapped to premises, premise statuses.
- **`holding_bar_policy`.** This table in the rules file is data, but it is not sourced. It is the
  gating the old pruner applied, kept so earlier results reproduce. The sourced statement of each
  bar is the rule that cites the holding.

## Two views of one evaluation

**Compat view** (`evaluate_claim`, `prune_claims`). The original `ClaimEvaluation`, unchanged. It
reproduces the previous pruner exactly, so frozen results replay. It still uses the typed-in
`merits_win_prob_bps` and the fixed 3,500 bps adverse-inference shift, and it still refuses a claim
outright whenever a bar's contract term is present.

**Graph view** (`evaluate_claim_graph`, `prune_claims_graph`). Five statuses:

| Status | Meaning |
| :--- | :--- |
| `BARRED` | A sourced rule of law or a contract term disposes of the claim. |
| `UNSUPPORTED` | The claim as submitted is not made out: bad or non-holding citation, missing element, false or missing premise. |
| `OPEN` | The outcome turns on something not established. The open questions are listed. |
| `STANDING` | Nothing encoded disposes of it. Read this together with the coverage level. |
| `NOT_ASSESSED` | The graph has no coverage for this claim type. Silence is not permission. |

When both apply, `BARRED` is reported ahead of `UNSUPPORTED`. No probability or weight is typed in
anywhere in this view. Uncertainty appears as open questions: a disputed `fact`, a
`bar_applicability` condition that is not established, a contested `defeater`, and, under the
optional policies below, `authority` or `attestation`.

### Where the two views differ

The compat view is the old behaviour, kept for reproducibility. The graph view is the one to read.
They can disagree in both directions, each for a stated reason:

- **Compat refuses, graph says `OPEN` or `STANDING`.** The compat view refuses whenever a bar's
  contract term is in the packet, and refuses a cause claim that does not recite the elements
  listed in the Kuratle entry. The graph view asks whether the bar's conditions are established,
  and decides notice and cure on this contract's own condition.
- **Compat admits, graph says `BARRED`.** The record establishes a bar's conditions although the
  packet does not record its contract term. The compat view keys on the packet and cannot see it.
- **Compat admits, graph says `UNSUPPORTED` or `BARRED`** when the caller supplies a corpus that
  leaves out a holding the rule graph relies on. The graph's own pinned holding still applies.

With the pinned corpus supplied, a test over generated claims shows the second case is the only
way a compat-admitted claim is disposed of in the graph view.

On input that violates the schema's types (for example a precedent entry whose element list is
`None`), the old pruner sometimes raised where the new one returns a refusal. It never raises where
the old one returned.

### When a bar applies

A declared bar applies only when its conditions hold. Each condition says where it is established:
by a contract term, by the claim type itself, or by a fact in the record.

For a fact-based condition, both sides may speak: the responding party through `bar_facts`, the
claimant through `bar_replies` (or through a premise of the same name in its own claim). The engine
cannot check evidence, and a bar is the responding party's to establish, so:

| Claimant says | Respondent says | Condition is |
| :--- | :--- | :--- |
| established | established, nothing, or anything but a denial | established (conceded) |
| anything but established | denies it | refuted: the bar does not apply |
| established | denies it | open (`contested`) |
| nothing | established | open (`asserted_by_respondent_only`) |
| denies or disputes it | established | open (`contested`) |
| denies it | nothing | open (`denied_by_claimant`) |
| nothing | nothing | open (`not_in_record`) |

An assertion in a party's own favour never settles a condition by itself. A concession against
interest does: the claimant conceding a condition establishes it, and the respondent denying a
condition of its own bar refutes it. Conditions established by a contract term or by the claim
type need no concession (`R1` applies on the anti-reliance clause and the nature of the claim).
A claimant who wants to deny a bar's condition should do so through `bar_replies`: a `false` premise inside the claim defeats the claim
under the premise rules, as it always has.

Example: `R3_INTEGRATION_BAR` rests on SIGA's statement that promissory estoppel does not apply
"where a fully integrated, enforceable contract governs the promise at issue". Both conditions must
be established. When the packet records an integration clause the bar is always considered, and
is `OPEN` on both conditions until they are settled. When the packet records none, the bar comes
into play only once a party addresses its conditions, and applies if they are established.

SIGA's second holding, that an express agreement to negotiate in good faith is enforceable, does
**not** lift this bar. Where that agreement sits in the integrated contract, the contract governs
the promise, estoppel is unavailable, and the remedy is a contract claim. That contract claim is a
different claim type which the schema does not model; `rules/COVERAGE.json` records the gap. An
earlier draft of this graph encoded the second holding as defeating the bar. An independent review
caught that as an inversion of the case and it was removed.

The engine supports defeat links between rules (`defeated_by`), and tests exercise them with a
synthetic rule. No rule in the shipped graph uses one.

### Necessary-element rules

`R6_MAE_DURATIONAL_THRESHOLD` takes its two factual elements from the pinned Hexion entry. An element shown
false bars the claim. An element absent from the record, or elements shown without citing the
holding, leave the claim `UNSUPPORTED`. A disputed element leaves it `OPEN`. The rule applies even
if the caller's corpus omits Hexion.

`R7_NOTICE_AND_CURE` reaches only contracts that require notice and cure, and is decided by this
contract's own condition (notice given and the cure window afforded). The claim is not required to
recite the three steps that the contract in Kuratle happened to list.

`R4_INTENTIONAL_FRAUD_PRESERVED` records that the anti-reliance bar does not reach intentional
fraud inside the contract. It changes no outcome; it exists so the graph says so explicitly.

### Holdings the rule graph does not know

A caller may supply precedent entries that are not in the pinned corpus, or that reuse a pinned id
with different content. The engine applies such a holding as supplied, because the compat view
always did, but the step is marked `not_in_corpus` or `differs_from_corpus`, carries no rule, and
is never reported as verified. A supplied entry that differs from the pinned one is not treated as
the pinned one.

### Optional policies

`EvaluationPolicy` can make the graph view stricter. Both switches are off by default and neither
affects the compat view.

- `treat_persuasive_only_bars_as_open`: a bar keeps its force only if it rests on controlling
  authority. A trial-court holding, or a holding of unknown weight from outside the pinned corpus,
  yields `OPEN`.
- `require_attested_interpretations`: a bar whose cited proposition nobody has attested is `OPEN`.
  Today that is every bar.

In `cases/AUTHORITY.json`, weight depends on voice as well as court: only a holding carries
weight. A dissent, dicta or a reserved question is `none_not_a_holding` whatever the court. A
trial-court rule later adopted by a higher court deserves more than `persuasive`; no such adoption
is recorded because none has been pinned.

## Derivations and replay

Each evaluation carries its ordered steps. A step names its rule, its precedent and the pinned
source, and states its effect. The record also carries a hash of everything it was computed from:
the claim, the clause packet, the dispute context, the supplied precedents, both sides' bar facts
and the policy.

`claim_pruner.replay_graph_evaluation` takes the original inputs, runs the evaluation again, and
compares every field of the record with the fresh result: the outer status, open questions,
coverage, derivation and compat result, and the inner analysis step by step. An empty result means
the record is exactly what this engine and this version of the graph produce from those inputs,
and that those are the inputs it was made from.

What replay does not show:

- **That the engine or the rules are right.** The re-run uses the same engine, so an error in a
  rule or in the code reproduces faithfully. Replay is a reproducibility and tamper check, not an
  independent verification of the legal reasoning.
- **That the inputs are true.** The inputs hash ties a record to its inputs. Nothing ties the
  inputs to the world: contract terms and facts are not pinned.
- **Anything, if the checker is given a forged record together with forged inputs.**

Three practical limits. Records are compared in a plain canonical form, so an object that lies
about its own equality does not pass, and a badly malformed record is reported as a failed replay
instead of raising. The loader caches the graph by each file's modification time and size, so an
edit that preserves both is not noticed until the process restarts. And a supplied precedent
index whose keys differ from its entries' ids fails replay even when honest.

`check_derivation_consistency` is the weaker check that needs no inputs. It confirms the record is
internally coherent and matches the graph. A record can pass it and still not be what the inputs
give, which is why replay needs the inputs.

`explain` renders the steps as sentences. Each carries an `authority_check`:

- `verified`: the cited precedent is the pinned one, its saved opinion hashes correctly, and the
  opinion contains the quote in the right voice.
- `unverified`: the source is not pinned (a contract term or premise in the claim path), is not in
  the corpus, or differs from the corpus.
- `derived`: no external source. The closing result sentence is always `derived`.

`authority_check` is about the authority only. It does not say the authority was applied to true
facts: every sentence also carries `facts_pinned: False`, and the result sentence says so.

## What is not done

1. **No legal review.** Every rule is `unreviewed`, every interpretation `unattested`, and later
   treatment of every holding is `unverified`. The applicability conditions are the builders'
   reading of the pinned quotes, and one such reading was already wrong (see above).
2. **Some pins are weak.** The sentence pinned for `R1` is the court's summary on a point the buyer
   conceded. The passage pinned for `R7` recites one contract's terms. `review_notes` on each rule
   record this.
3. **Benchmarks still report the compat view.** Nothing has been re-run in the graph view, and
   the graph view has not been tested against decided cases.
4. **Contract terms and facts are not pinned in the claim path.** `ClausePacket` is still a fixed
   form and a premise still carries a free-text evidence reference. The pinned node types in
   `mechanism/frame_graph.py` exist but the claim schema does not use them yet.
5. **The conditional solver is separate.** `solve_conditional_frame_graph` branches on disputed
   facts, but the caller still supplies what each branch means economically. Open questions from
   the graph view are not yet fed into it automatically.
6. **Coverage levels are declared, not audited.** Six claim types are `doctrine_partial` on the
   strength of six rules and eleven precedent entries. A `STANDING` result means only that none of
   those disposes of the claim.
7. **The refusal tag `barred_by_integration_clause_ev3` survives** in the compat view because
   frozen result files contain it. The rule behind it cites the pinned SIGA holding.
8. **Lean-dependent tests need the pinned Lean binary.** The rule-graph tests
   (`tests/test_rule_graph.py`) do not, and pass without it.
9. **The burden of proof is not modelled.** The Hexion entry lists "invoking party bears burden"
   among its elements. The graph view leaves it out, because it is not a fact a party can show;
   who bears the burden does not otherwise affect a result. The compat view still requires it.
