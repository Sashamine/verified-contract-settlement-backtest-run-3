# The flow: a contract and two statements in, both cases and a proposal out

One command path from documents to a proposal, for a dispute between a founder and the investor
side under a Delaware financing or stockholders' agreement.

```
python3 -m flow read  flow/disputes/northwind_s1     # models read the contract and the statements
python3 -m flow build flow/disputes/northwind_s1     # no model is called; writes OUTPUT.json and REPORT.md
```

## What goes in

A folder with five files:

| File | What it is |
| :--- | :--- |
| `contract.txt` | The agreement. |
| `agreed_facts.txt` | Facts both sides have signed off. May be empty. |
| `founder.txt`, `investor.txt` | Each side's own account, in its own words. No legal form is needed. |
| `dispute.json` | The agreed share counts and cash limits, whether the Founder's employment has ended, and the numbers each side declares about itself (what a share is worth to it, what going on would cost it). |

## What happens

1. **Reading (`flow/intake.py`).** Models from different vendors each fill in the same two
   checklists (`flow/forms.py`): 22 questions about the contract, and for the statements which
   complaints each side makes, each side's position on 17 facts, and the figures each text gives.
   Every answer that says something is there must copy a passage, and the passage must be found in
   the right document: a side's position can only be quoted from that side's own statement. A
   figure of 1,000 or more must appear in its own passage. A passage shortened with dots counts
   only if every piece of it is in the document, in order and close together.
2. **Agreement between readers.** An answer enters the record only if readers from at least two
   vendors give the same answer, each with a passage that checks out, and no reader gives a
   different one. An answer that nothing can back ("the contract has no such clause", "this side
   does not make that complaint") takes three vendors. Contract terms and complaints that fail this
   stop the build until a named person settles them in `review.json` with a passage; that is only
   possible where at least two readers answered and differ, and it is printed at the top of the
   report. A person cannot overrule readers who agreed, and cannot settle what a statement says
   about a fact or a figure: those stay open. One exception to "no reader differs": what a side
   asks for itself (a complaint it makes, the figure it asks). There a reader who did not find it
   does not outvote two who did and quoted the passage. Found by only one, it is listed as
   possibly raised and not counted. What the other side concedes stays strict.
3. **Both cases (`flow/build.py`).** Each complaint becomes a claim and goes through the rule
   graph. Every encoded bar is tested against every claim whether or not the other side raised
   it. A fact is established only if the agreed facts say so, both sides say so, or the side it
   counts against concedes it. Anything else, including silence, is an open question with the side
   to ask. The readers are not asked for conclusions that mix fact with what the contract means:
   whether a termination fell in the protected period is worked out from the dates and the
   contract's period, and whether it was a valid termination for Cause from whether written notice
   was given, where the contract requires notice and counts a termination without it as one without
   Cause. A signed contract no text challenges is taken as binding. A clause in which the Founder
   gives up claims based on statements outside the agreements is applied to a claim on a promise
   made before signing. A figure counts only if the agreed facts give it or the side that would pay accepts
   it. A higher ask is cut to an agreed figure. What the paying side accepts is the least that is
   owed, and anything asked above it is a question; until it is answered that outcome shows a floor
   and no package.
   Where a fraud claim rests on a representation in the contract, the flow also builds the
   contract's own indemnity claim for the same loss as a fallback, where the contract's indemnity
   runs to the Founder, and lifts the threshold and cap where the contract does so for a
   representation known to be false.
4. **Outcomes.** Every way of answering the open questions (up to ten) is worked through and
   reduced to which claims hold. If an answer brings a further question into play, the list grows
   until every claim is settled on every set of answers. Answers that contradict an established
   claim are dropped, and
   questions that change nothing are listed separately. Each distinct outcome shows what the
   claims that hold come to. Neither side's cost of going on is used as a bargaining chip, so a
   claim that fails earns nothing for having been brought. No probability is typed in or
   estimated anywhere.
5. **Optional swap.** Where both sides would do better, by the values they declared, with a
   different mix of cash and shares, that is shown separately from what is owed, with a warning
   that its price moves with the declared values.
6. **Arithmetic.** With `--lean` (or `LEAN_BIN`) each package is checked by the Lean kernel:
   shares add up, cash and indemnity limits hold. Without it the report says the check was not run.

## What each verdict means

| Verdict | Meaning |
| :--- | :--- |
| holds | A claim that rests on the contract's own terms, with every fact and figure it needs established. Conditions on payment such as a release, and defences outside the terms checked, are not looked at. |
| fails | An encoded rule or a contract term disposes of it, or a fact it needs is agreed or conceded to be untrue. The reasons are listed with their source. |
| turns on | It depends on the listed open questions. The report says which answers make it hold. |
| not decided here | For fraud, implied-covenant and estoppel claims the rule graph holds only what can defeat them. When nothing does, whether the claim succeeds is left as a question for whoever decides the dispute. |

## What this does not establish

- **That the readers are right.** Agreement between vendors and a matching passage show that
  independent readers took the same thing from words that are really there. Any passage of twenty
  characters from the right document backs an answer, whether or not it supports it. Readers can
  share a mistake, and a statement written to mislead readers may mislead all of them. Each side
  can see how its statement was read, with the passages, at the end of the report.
- **That the rules are right or complete.** No lawyer has reviewed the rule graph. It covers seven
  kinds of claim and six rules. `backtest/` is the test of three of those rules against decided
  cases; until it has run on enough cases, how often a rule here disagrees with a court is not
  known. The report lists known limits next to any claim they touch. Several of the facts asked
  about are partly questions of what the contract means; they are marked.
- **That a declared value is true.** What a share is worth to a side is that side's own number. A
  side that misstates it moves the price of the optional swap in its own favour (on the first demo
  dispute, by about $145,000). What is owed does not depend on declared values.
- **How anything above the dispute escrow gets paid.** Cash owed each way is set off first. What is
  then owed to the Founder is counted only up to the escrow balance, which is the engine's cash
  limit; the report says so when that limit bites, and no swap is worked out for that outcome.
- **Anything about a claim listed under "Not handled"** in the report.
- **That a signed set of outcomes is enforceable.** The report is not a settlement agreement and
  not a mediator's proposal. Turning its outcomes into a binding agreement is a drafting step that
  has not been built or reviewed.
- **That the run records are genuine.** The operator is trusted. Run records are self-hashed files:
  they catch accidents, not an operator who rewrites them. A hostile setting needs the commit
  discipline of the backtest kit, which the flow does not have.

## Demo disputes

`flow/disputes/` holds three folders written from the stored dockets by
`scripts/make_flow_disputes.py` (run it with `--check` to confirm they match):

| Folder | What it shows |
| :--- | :--- |
| `northwind_s1` | Facts agreed. One proposal. |
| `northwind_s1_stuffed` | The same dispute with a $950,000 fraud claim added. The claim is barred and the proposal does not move. |
| `northwind_s4` | Falsity agreed, knowledge contested. Several outcomes: fraud, the contract's own indemnity with or without its threshold, an amount still to be decided, or nothing. |

The tests (`tests/test_flow.py`) use stand-in readers whose answers the test author wrote, so they
test the machinery and say nothing about how well models read. Three vendors' models read an
earlier version of the checklist on 9 December 2026 (commit `b25dc3a`): all three agreed on every
contract term, and they split on the questions that mixed fact with contract meaning, which is why
those are now worked out instead of asked. The current checklist has not been read by models yet.
To run real readers, copy `MODELS.example.json` to `MODELS.json`, list one model from each of three
vendors, and run `read` then `build`.
