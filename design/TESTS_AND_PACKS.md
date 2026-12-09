# Tests and packs: design for the general layer (draft 1, after review)

Status: a proposal, reviewed on paper by two independent agents (Delaware law; method). Nothing here
is built. No lawyer has reviewed it. It would replace the "rule = one holding's fact pattern keyed to
a contract flag" design of `rules/LEGAL_RULES.json` and the founder-specific checklists of
`flow/forms.py`. Section 8 lists three cheap experiments that should run before the build.

## 1. What run 2 showed

Run 2 (52 Delaware rulings on motions to dismiss, 2026; registration 9aa102ff...) scored the three
encoded bars. They wrongly barred 1 of 5 surviving claims and missed most bars courts applied, and 17
of 21 dismissals with agreed labels were recorded as "no rule for this".

Reading the courts' own sentences instead of our labels:

- Implied covenant, 14 rulings: every one asks whether there is a gap in the contract for the
  covenant to fill. 10 of 11 dismissals say there is none because the contract addresses the conduct
  (we had split these into "express right" and "no rule"). All 3 survivals say the contract does not
  address the conduct, or gives one side discretion. The one wrong bar is the discretion case.
- Promissory estoppel, 3 rulings: 2 dismissed because the contract governs the promise; 1 because no
  promise was pleaded.
- Fraud, 16 rulings: 3 dismissed as the contract claim relabelled; 2 because a promise about the
  future needs more than non-performance; 1 no false statement; 1 too little detail; 1 too late;
  1 pre-empted; 1 partly on non-reliance; 3 split in part; 3 survived.

The old design encoded one instance of a test (Nemec's facts) as a rule, and its labels hid the rest.
These rulings were read while designing this. They cannot be used to test it.

## 2. Principles

P1. Encode the test, not the case. A test is the ordered set of questions a court asks. Authority is
pinned twice: the sentence that states the test, and a holding for each branch.

P2. Every question declares where its answer comes from:
- `contract`: a closed question about one identified clause, read by several vendors with a passage.
  Only where the clause expressly permits, forbids or fixes the very thing asked about.
- `interpretation`: what a clause means where its words do not settle it, or where the sides point to
  different clauses. Courts treat this as contested (Oxbow reversed the trial court on whether a gap
  existed at all). Named, with the clause, and handed to whoever decides.
- `fact` and `figure`: established only by the agreed facts, both sides, or a concession.
- `judgment`: bad faith, reasonableness, intent, reliance. Named, with the test's wording, and handed
  to whoever decides.
No reader is asked for a legal conclusion.

P3. "Open" is typed, and `no_test` is computed, never chosen:
- `unanswered`, `contested`, `interpretation`, `judgment` as above.
- `no_test`: every cell of (test, kind of claim, path through the questions) must hold `fails`,
  `go to the next test`, or a named `judgment`/`interpretation` with a pinned sentence. An empty cell
  is `no_test`, and a check rejects any cell left unclassified. A catch-all such as "does the rest of
  the claim succeed" is `no_test`, not `judgment`.
- Reported per claim (share of answer sets that end in `no_test`) and per branch (times reached,
  times `no_test`), and shown to users as a gap in the system.

P4. Parties are roles (`claimant`, `respondent`), bound to named parties per dispute.

P5. What is specific to a kind of contract lives in a pack: the terms to read, the claims the
contract itself creates and what each needs, and the arithmetic for what is owed.

P6. Each pack carries its own arithmetic for what is owed, behind a common interface and built from a
small set of primitives proved once in Lean (conservation, set-off then limit, threshold and cap,
refusal of an unmet condition). The generic deal solver is used only for the optional swap. (The
solver cannot express set-off, thresholds or the cause condition without turning them into constants
Lean no longer checks, and it would bring bargaining back into "what is owed".)

## 3. Reading that every non-contract test shares

- S1, what is complained of. Readers pick sentences, by number, in the claimant's statement. Agreed
  when two vendors pick the same sentence. Each agreed group is handled separately. A lone pick is
  listed, not counted.
- S2, which clauses might speak to it. Every vendor and both sides nominate clauses by number.
  Nominating is not voting.
- S3, per nominated clause, a closed question: does this clause expressly permit, forbid or fix the
  conduct in those sentences? "Yes" needs two vendors on the same clause and none saying no. "No
  clause does" needs three vendors. Different clauses with none shared is `interpretation`.
- Contract readers see only the agreed sentences from S1, not the statements.

## 4. The tests, first set

T1. Implied covenant. The covenant fills a gap the parties did not foresee, or requires that
discretion the contract gives be used in good faith.
- An agreed clause expressly authorises the conduct complained of -> fails (no gap).
- The clause gives one side discretion: does it also say the holder may consider only its own
  interests (`contract`)? Yes -> fails. Does the contract define the good-faith standard
  (`contract`)? Yes -> this is a claim on the contract, not this test. Otherwise -> not barred;
  `judgment`: was the discretion used arbitrarily or in bad faith. "Sole discretion" alone does not
  change this. A clause with both fixed and discretionary parts is treated as discretionary; "fixed"
  needs every vendor when the clause contains words of discretion.
- No clause speaks to it -> `judgment`: is this a development the parties did not foresee, and would
  they have forbidden the conduct had they considered it.
- A complaint that a right or condition was satisfied by deception is not "authorised conduct".
- An agreement may remove fiduciary duties; it cannot remove the covenant.

T2. Promissory estoppel and unjust enrichment. Unavailable where an enforceable contract between the
same parties governs the promise or the relationship.
- Fails only if: an agreed clause governs this promise; the respondent is a party to the contract; no
  side attacks the contract's validity (a claim to undo it counts as an attack); and the promise was
  not made after signing.
- A promise after signing is a question of modification or waiver: `no_test` for now.
- No "fully integrated" requirement and no requirement that the promise predate a term sheet.

T3. Fraud that restates the contract claim. Fails only where the claim says no more than that the
respondent broke the contract or never meant to perform it. It does not fail where the claimant says
the respondent knowingly made a false statement of fact, including one written in the contract, or
where fraud would give a different recovery. So "the contract addresses it" does not defeat a fraud
claim; for a false representation in the contract it is the basis of the claim.

T4. Reliance on statements outside the contract (today's rule, kept): inside or outside; the
claimant's own non-reliance statement; a waiver of claims on outside statements; the scope of any
fraud carve-out. Decided per statement, so a claim can fail in part.

T5. What a fraud claim needs. From the papers: who said what and when; fact versus opinion or sales
talk; for a promise about the future, whether the claimant points to anything beyond non-performance
(a `fact` question to the claimant); for concealment, a duty to speak. For the decider: knowledge or
reckless indifference (unless the contract narrows it to knowledge), intent to induce, justifiable
reliance, resulting loss.

T6. Time. Contractual periods from the contract; three years for most claims, from dates as figures.
When time started and whether it was paused are `judgment`.

T7. The contract's own conditions (notice and cure, thresholds, caps): pack level, already built.

Authorities to pin and verify before encoding. Checked today through secondary summaries only:
Johnson & Johnson v. Fortis (Del. 2026), Miller v. HCP (Del. 2018), Levy Family Investors v. Oars +
Alps (Del. Ch. 2022), Swipe Acquisition v. Krauss (Del. Ch. 2020), SRS v. Sphera (Del. Ch. 2026).
From the reviewer's memory, not checked: Dunlap v. State Farm (Del. 2005), Oxbow Carbon v. Crestview
(Del. 2019), Dieckman v. Regency (Del. 2017), Baldwin v. New Wood (Del. 2022), Kuroda v. SPJS (Del.
Ch. 2009), Chrysler v. Chaplake (Del. 2003), Stephenson v. Capano (Del. 1983), 10 Del. C. 8106,
Wal-Mart v. AIG (Del. 2004). Already pinned: Nemec, SIGA, ABRY. The conditions in T2 are cautions
the reviewer could not verify.

## 5. Packs

One data file per kind of contract: `terms` (closed contract questions), `claims` (claims on the
contract: who may bring, elements with answer source, amounts), `derived` (conclusions worked out
from terms and plain facts), `owed` (the pack's arithmetic, from the proved primitives),
`not_handled`. The general tests are not in packs. An unknown contract gets no pack and only the
general tests; everything contract-specific is reported as `no_test`.

## 6. Backtest, protocol 3

The last protocol's labels mirrored our own rules, which is how one test came to look like three
things. So:
- Step A. Labelers see no list of tests. Per count they record the disposition, the deciding
  sentence, and the reason in their own words.
- Step B. Separate mappers, who did not do step A, assign each reason to a test question or to "none
  of these". Two invented decoy tests are in the list; how often a decoy is chosen measures forced
  fit.
- Step C. The free-text reasons are grouped with no list. Groups inside one test show the test is
  too coarse; groups under "none" show what is missing.
- Formalizers answer the tests' own questions from the complaint's facts and the contract terms
  quoted in the opinion.
- Fresh opinions only: decided 2025-05-01 to 2025-12-31 and December 2026.

What to expect: about six scoreable implied-covenant rulings per 52 opinions. That is enough to find
gaps and wrong test structure. It is not enough to bound the rate of wrong "fails", which needs about
60 clean cases per branch.

## 7. What does not change

Reading with several vendors and passages; how facts and figures are established; working through
every answer to the open questions; no probabilities; no cost-splitting; the Lean check; the review
list; the registration discipline of the backtest.

## 8. Known risks, and three experiments to run before building

What the existing data says: vendors almost never contradict each other (closed contract questions
57 of 57 unanimous; no yes-against-no among formalizers), but often only one of three finds the
relevant term (formalizers agreed on "is there an express right" in 8 of 20 cases and on "is there
discretion" in 3 of 20). Plain facts agreed 22 of 25; mixed questions 4 of 20. So expect S3 to settle
15 to 40 percent of cases from the documents, with the rest typed as `interpretation`.

1. Wrong "fails" may rise, because T1 can fail a claim without a concession. Experiment: run S1 to
   S3 on run 2's surviving claims and count how often two vendors return "expressly authorised".
2. Agreement may collapse on S1 to S3. Experiment: about 80 model calls on the demo disputes and ten
   opinion backgrounds, comparing free-form answers with the two-pass clause questions.
3. Pack arithmetic may regress. Experiment: express the founder pack's "owed" through the proposed
   primitives and run the existing fuzz comparison against today's arithmetic.

Also: a claimant can describe a complaint narrowly, or split it, to dodge a clause, and a respondent
can nominate a loosely related clause. Nominations from both sides and per-clause closed questions
limit this; they do not remove it.
