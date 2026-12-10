# Reading steps, and an experiment on them

Status: an experiment. Nothing here is used by the flow yet, and no lawyer has reviewed it. Two
independent review agents (one on method, one on Delaware law) attacked each version before it ran.

## Why this exists

Backtest run 2 showed that the rules encoded one case's facts instead of the question courts ask.
For the implied covenant the question is whether the contract already speaks to the conduct
complained of. The design in `design/TESTS_AND_PACKS.md` answers that with two reading steps that
every such test would share. Before building the tests, this experiment checks whether the steps
work on real text.

- `passages.py`: a text is cut into numbered pieces, mostly sentences (headings and stray footnote
  numbers are joined to a neighbour). Readers point at passages by number. Two readers point at the
  same text when their passages share at least half the shorter one. A group of passages needs
  every pair to do so; a chain of overlaps is not a group.
- `steps.py`: the two steps and the rules for combining readers.
  - find: each reader points at what the claim complains of (one short passage, a second only for
    a separate complaint) and nominates passages of contract wording that might speak to it.
    Nominating is not voting. An answer that points outside the text is unusable as a whole; a
    passage that is too long is cut to the limit and counted.
  - decide: each reader names the one nominated passage that decides the matter (or "none"), then
    picks one closed answer for every nominated passage: a right on fixed terms; an outcome left to
    the responding party's decision; a duty to do or not do the very act; a condition the conduct
    is said to have undermined; not about this. There is no answer for doubt.
  - combining: a complaint is settled by the contract only when at least two vendors name the same
    passage as decisive, all three give it the same settling answer, and no vendor read as
    discretion or a condition any passage that some vendor named as decisive or as defining a word
    the decisive passage uses. If two vendors read any passage as discretion or a condition, the
    complaint is `discretion` or `condition`, which never defeats a claim. "No term speaks to it" takes three vendors saying "none". Everything else is
    `interpretation`: named and left to whoever decides. A claim fails only if every thing it
    complains of is settled; if some are, it is `narrowed`, which is not a fail.
- `probe.py`: runs the steps and writes `REPORT.json`.

No reader is asked whether a claim succeeds, whether anyone acted in bad faith, or what a court did.

## Version 1, on backtest run 2's opinions (done; those opinions are now used up)

Run by the operator on December 9, 2026 (`reading/runs_pilot`, `reading/runs_probe_1`). Every one of
114 answers was usable. On all 16 opinions two vendors pointed at the same complaint (chance: 12%).
No claim the court let go on was marked as failing, but the steps said "fails" for only 2 of 11
claims dismissed on a contract ground, so that shows nothing. Vendors gave the same answer about a
relevant passage 41% of the time against 75% needed.

The cause: an answer "unclear", defined as "careful readers could differ", was used 28, 16 and 3
times by the three vendors. It measured each model's guess about other readers, and under the rule
that any doubt anywhere blocks a result, those guesses about side passages blocked 4 of the 11
dismissals from settling. Version 2 removes that answer and asks each reader for the one decisive
passage instead.

Version 2 was designed after seeing those results, on those opinions. So version 2 is tested only on
opinions nobody here has read: backtest run 3.

## What version 2 runs on

Backtest run 3: a fresh repository made from this kit by the operator, taken through the kit's steps
1 to 4 only (opinions selected by the rule below, case files, screening, labelling, registration).
No formalizer is run. What the court did with each claim is worked out by the kit's own rules from
its labellers, who read only the court's analysis; the reading steps see only the background. The
registration freezes this code, so the experiment is run from that repository's own copy, and its
records are kept outside it.

**Selection rule, fixed before looking at any outcome (revised before any case was added; see
below).** Written rulings on a motion to dismiss that decide an implied-covenant count under Delaware
law, at least 8,000 characters, with distinct background and analysis headings, not one of backtest
run 2's opinions, from either source:

- federal courts (any United States District Court or Court of Appeals) decided 2025-11-30 to
  2026-12-09, found by the CourtListener opinion search `"implied covenant" AND "Delaware law"`;
- Delaware's own courts decided 2025-11-30 to 2025-12-31, from the official Delaware courts opinions
  site with run 2's funnel (Delaware's 2026 opinions were all considered in run 2).

Posture is a filter, not part of the query: only rulings on a motion to dismiss under Rule 12(b)(6)
or its Delaware equivalent; not 12(c), summary judgment, or a ruling on leave to amend. A Magistrate
Judge's report is left out unless the docket shows it was adopted.

Every opinion that meets the rule goes in. 2025-11-30 is the second-latest vendor training cutoff in
`backtest/MODELS.json` (openai, 2025-08-31) plus the kit's 90-day buffer. So at most one vendor
(anthropic, cutoff 2026-06-30) may have seen any of these rulings. One vendor remembering a ruling
cannot settle a claim by itself, because settling needs all three. It can keep one open, which would
make "no wrong fails" look better than it is. So a surviving claim that would have come out as
failing had that vendor answered like either of the other two makes the wrong-fail question "cannot
say". The report also shows, per vendor, how often it alone differed from the other two, by channel
(its answer on the decisive passage, its decisive pick, a discretion or condition answer, passages
it listed as relied on). Federal rulings predict Delaware law rather than make it, which matters for the law but
not for whether the reading works.

Why the rule was revised: the first rule (federal only, 2026-09-28 onward, so that no vendor could
have seen a ruling) returned no federal opinions at all on CourtListener; the operator reported
counts only, no case was added, and no outcome was looked at. If the revised rule gives fewer than
8 implied-covenant claims with an agreed ruling, the run stops and is reported as too small; it is
not widened further, because any earlier ruling would be one two vendors may have seen.

Federal courts tend to dismiss implied-covenant counts as duplicative briefly, often without quoting
the term (the legal reviewer, from memory). So on these rulings "caught" will understate what the
reading can do, and a dismissal the steps leave open is weak evidence of a miss. A wrong fail against
a federal survival remains a clear error. Results are reported by court, and run 3's "caught" is
never pooled with run 2's. Separating dismissals that rest on a quoted or paraphrased term from bare
duplication would need a labeller field the kit does not have; it is not done here.

Only claims that at most one vendor may have seen (decided after the cutoff plus buffer of all
vendors but one) count toward the conclusions; the selection rule makes that all of them, and any
other is reported only. Only implied-covenant claims
count. Promissory estoppel is not read at all in run 3: version 1 showed the steps do not work for
it, and it is to be redesigned around whether a binding contract governs the subject of the promise
rather than a quoted term.

The kit's `register` refuses a model list with no formalizer. One model is marked as formalizer to
satisfy it; no formalizer run is made, and the kit's own score (which would report those runs
missing) is not used for anything here.

## Run 3 found nothing to test on, so the question is split in two

The revised rule found 4 federal and 68 Delaware opinions in its window and kept none that decide an
implied-covenant count (operator, December 9, 2026; counts only, no outcome seen). There are no
rulings yet that two of the three vendors cannot have seen and that version 1 was not tuned on. So
the two things the experiment asks are separated, each with a source that can answer it honestly:

**Run 3a, do the readers agree (now).** Whether vendors point at the same complaint, name the same
decisive passage and read it the same way does not depend on what the court did, so it can be
measured on opinions the vendors may have seen. Selection rule, fixed before any case is added:
Delaware Court of Chancery and Superior Court opinions decided 2024-01-01 to 2025-11-29, from the
official Delaware courts opinions site with run 2's funnel, keeping those that decide an
implied-covenant count under Delaware law on a Rule 12(b)(6) motion. None has been read here. It runs
in the run-3 repository (no case had been added) with `--purpose agreement`: the agreement and
pointing rules below apply to every item; nothing is concluded about what courts did, and those
numbers are reported only. Memory could make vendors agree more than they otherwise would; that is
declared, and is why this run concludes nothing about courts. If it yields fewer than 8 items, it is
reported as too small.

**Run 4, does it get claims right (prospective).** Version 2 is frozen as it stands after run 3a.
Every ruling in scope (Delaware's own courts, and federal courts applying Delaware law) decided after
run 4 is registered is added as it is published, by the same funnel, and the full experiment is run
on it. No vendor can have seen any of them, and nobody here can have tuned on them. Its conclusions
are drawn when at least 8 implied-covenant claims have agreed rulings. At run 2's rate (14 such
claims in about eleven months) that is roughly six months. If run 3a shows the readers do not agree,
run 4 waits for a fixed version and is registered then.

## Run 3a's result, and version 3

Run 3a (December 9, 2026; `reading/runs_v2_3a`) is "cannot say" on agreement: of 26 opinions kept,
only 9 became items, because the kit kept a claim only if its labellers agreed on what the court
did, which an agreement run does not need; and only 5 of those had three or more passages to choose
from. Described, not concluded: two vendors pointed at the same complaint in 9 of 9; all three named
the same decisive passage, or all said none, in 8 of 9; all three read it the same way in 5 of 9, and
every split was "a right on fixed terms" against "a right leaving a choice". On one claim the court
let go on (a redemption right, where the complaint was the choice of assets paid), two vendors read
the right as fixed, which would have been a wrong fail; the third vendor's dissent kept it open. On
one earn-out clause that gave the buyer discretion but forbade bad faith, no answer fitted.

Version 3 replaces the single label with four plain questions per passage (is the term about this
conduct; does it permit, require or forbid, or set a condition; does it leave a choice about the
conduct; if so, does it say how the choice must be made) and derives the label from the answers. A
choice with a standard written into the term ("not in bad faith", "reasonably") is a new label that
settles as `express_term_governs`: the claim, if any, is for breach of that term. The combining rules
are otherwise unchanged. Version 3 was designed after looking at three of run 3a's nine opinions.

After review, version 3 asks five questions (the fifth: does a written standard apply to the conduct
complained of, and not just to another decision under the term). "Choice" has one meaning: deciding
only whether and when to use a right on terms the term fixes is not a choice, nor is choosing how
many units to take at a fixed price. A limit on what may be chosen, a safe harbour ("deemed in good
faith once approved") and "sole discretion" are not standards. Version 2 kept every discretion open;
version 3 lets a choice with an applicable written standard settle as `express_term_governs`. That
change can only add fails, never remove them; in run 4 such results are reported separately, and a
report should describe them as "belongs under the express term", not as the claim losing.

**Run 3b, fixed before it is run.** The run-3 repository, re-registered with version 3
(`register --supersede`; no new screening or labelling). Items: every implied-covenant claim the kit
carries forward (two labeller families each found exactly one such count), whether or not the
labellers agree on the ruling, leaving out the nine cases read in run 3a
(`--exclude-cases-in reading/runs_v2_3a/REPORT.json`). `--purpose agreement`. The agreement and
pointing rules in the table below apply unchanged. If it yields fewer than 8 items, it is reported
as too small. Also reported: per question, how often all three vendors answered it the same way on
agreed decisive passages; answer cells dropped as unusable, per vendor; and label agreement both
with and without passages all three called not about this.

Declared before run 3b: nobody here has looked at the facts, labels or readings of its 17 cases;
it measures agreement only and compares nothing with courts; a claim goes in only if the labellers
agree there is exactly one implied-covenant count; its output goes to a new folder
(`reading/runs_v3_3b`), since run 3a's reads predate the new registration; and version 3, as run
in 3b, is the last change to the steps before run 4's fresh rulings, whatever 3b shows. If 3b shows
the readers do not agree, that is reported, and run 4 is not started until a further version is
fixed and declared.

## Run 3b's result, and the repeat-read check

Run 3b (`reading/runs_v3_3b`) is "cannot say" (7 qualifying items of 8 needed), and points the wrong
way: two vendors named the same decisive passage in 2 of 7 items, below the 40% chance figure. The
complaint was found in 7 of 8 (chance 18%), every answer was usable, and clear express rights and
duties were read the same way by all three. The split moved to the first question: whether a term
speaks to the conduct at all, typically one vendor naming a passage where two say none.

That question is the legal question itself, which courts also divide on, so the split may be a
reading defect or a real difference of judgment. Version 3 is not changed. Instead each vendor reads
the same prompts again (`reading/consistency.py`), on run 3b's 8 items and on run 3a's 9 cases
(read once more with version 3 first, `--only-cases-in reading/runs_v2_3a/REPORT.json`; three of
those 9 were looked at while designing version 3, so their cross-vendor agreement is descriptive
only). Two repeats per vendor and prompt; the decide step is re-asked with the earlier decide prompt.

Rule, written before any repeat. The verdict is on run 3b's and run 3a's cases pooled (one report,
`reading/runs_v3_repeat_REPORT.json`). It is applied separately to passage labels (on passages some
read thought relevant) and to decisive picks, using pairwise agreement with at least 20 pairs per
vendor, else "cannot say". A vendor whose repeats are at least 80% byte-identical to its earlier
read is left out of the rule, because its provider's defaults make repeats uninformative.

- **noise** if a vendor's agreement with itself, averaged over vendors, is below 70%, or its
  chance-corrected agreement (Cohen's kappa) averages below 0.40. Then the split is a reading
  defect, and the next step is to combine several reads per vendor (each vendor's majority over
  repeated reads) before combining vendors, not to change the questions.
- **systematic differences** if self-agreement is at least 85%, kappa at least 0.60, and agreement
  between vendors at least 25 points lower. That means vendors read the prompts in repeatably
  different ways. It does not by itself show the legal question is contested: one vendor with a
  steady bias would look the same, so the report names the vendor least in line with the others.
- **mixed** otherwise, reported as it is.

Also reported: self-agreement among repeats only (leaving out the earlier read, which came from an
earlier session), each vendor's answer distribution, and each vendor's agreement with the others.

## What the numbers are for, written before any version-2 run

| Question | Rule | If it goes the wrong way |
|---|---|---|
| Do the steps mark as failing a claim the court let go on? | No wrong fail among the surviving claims. It only counts if at least 2 surviving claims reached the second step and the steps said "fails" for at least 3 claims a court dismissed on a contract ground. Otherwise "cannot say". | The "fails" branch cannot rest on readers alone. It would need the responding party to point at the term and the claimant not to contest it. |
| Do vendors agree which passage decides the matter? | Leaving out items where all three say "none" (reported separately): and items with fewer than three nominated passages (also reported), the share of items where every complaint has a passage two vendors name as decisive must beat the chance figure (each reader picking at random among that item's passages and "none") by 25 points. At least 8 items, else "cannot say". | The readers are not finding the same clause; nominating and deciding must be redesigned before any test rests on them. |
| Do vendors read the decisive passage the same way? | All three give the same answer on at least 75% of agreed decisive passages. At least 8 such passages, else "cannot say". | The closed answers are not closed enough. This measure is taken only on passages two readers already picked, which are likely the clearest, and with no answer for doubt; it is not comparable with version 1's 41%. |
| Do vendors point at the same complaint, beyond chance? | Two vendors' main passages point at the same text on a share of items at least 30 points above chance. | Readers cannot find the complaint in an opinion's background. |
| Is the run usable at all? | Three vendors, and no vendor with more than 10% unusable answers. | The run is void and is reported only. |

Reported with no rule: the version-1 measure (all three agreeing about every passage some vendor
thought relevant), for comparison; how many dismissals on a contract ground the steps catch and what
the rest came out as; claims that settled although one vendor read another passage as discretion
or a condition; which vendors could have seen each opinion in training.

Passing the first rule is not evidence that the "fails" branch is safe: a handful of claims cannot
bound an error rate. Failing it is evidence that it is not. With perhaps 3 to 6 surviving claims,
"cannot say" is a likely and acceptable answer to it.

Also reported: how often three readers picked "none" although they read some passage the same
settling way (the result is then `no_term`, which is open).

## Predictions recorded before the version-1 run

The legal reviewer predicted, for the claims the court let go on:

- de_ch_396280: no wrong fail; votes split between discretion and condition.
- de_ch_397170: under the first wording, a wrong fail, because duties to negotiate and to take
  further action would be read as duties about the conduct. The `condition` answer and the narrower
  `requires_or_forbids` were added for that. Under the final wording: no wrong fail, at worst
  `narrowed`. Run 2 recorded that the contract bar was not raised in this case; it is kept in
  because the court still let the claim go on.
- de_sup_391420: no wrong fail; the payment criterion reads as a condition.

The practice dispute written as a Nemec case has a clause putting the timing of the repurchase "within
the sole discretion of the Company". The legal reviewer puts about 70% on a Delaware court finding no
gap there and 30% on a discretion that must be used in good faith. So its expected answer is
contested, and `discretion` would not be a reading error.

## Running it

On the run-3 repository after registration, from that repository's root, with `--out` outside it:

    python3 -m reading.probe run --pilot --source kit --backtest-root . --out <outside>/runs_v2_pilot
    python3 -m reading.probe plan --source kit --backtest-root .
    python3 -m reading.probe run --source kit --backtest-root . --out <outside>/runs_v2_run3

The pilot uses only opinions the kit's blinding checks left out, and reports only whether answers are
usable. It needs at least two; if the kit left out fewer, run the pilot instead on backtest run 2's
two left-out opinions (`--source run2 --pilot`, which are used up as evidence anyway). If any vendor
is above 10% unusable in the pilot, stop.

The experiment refuses to run if the repository is not registered, if any code file differs from
what was registered, if the code being run is not that repository's own, if `--models-file` is
given, or if any recorded read is stamped before the registration. Because those stamps are written
by the machine that makes the reads, the registration is also committed, pushed and its hash posted
publicly before the first read. A recorded read is never made again, and only the first recorded
read of each prompt by each model counts. The operator runs the models and never answers a prompt.

`--source run2` still runs on backtest run 2's report, for checking the code. Its results are not
evidence about version 2.

## Known limits

- An opinion's background is written by a court that knows the outcome, and it may not quote the
  contract term that mattered. In most of these backgrounds the implied-covenant claim is named in
  one or two sentences, so readers must infer what it complains of.
- A wrong number cannot be detected directly. It shows up as disagreement, or as "not about this"
  when the passage is put back in front of the readers.
- Cutting into pieces is mechanical. Footnote text from the PDF sits between sentences, and a few
  pieces hold a whole list of terms.
- "Everyone points at the top of the text" would count as pointing at the same complaint.
- Both sides nominating terms, which the design calls for, is not part of this experiment.
- Not handled by these answers: a right on fixed terms used to defeat a benefit already earned
  (the legal reviewer cites Pressman, from memory), and a promise made after signing that varies a
  term, which would read as `governs`.
- Three vendors must match for anything to settle, so the steps will leave many claims open that a
  court dismissed. That is the intended direction of error.
- Version 2 lets a complaint settle although one vendor read as discretion or a condition a passage
  that nobody named as decisive or as relied on. Such cases are listed in the report.
- On de_ch_397170 (version 1) all three readers marked duties to negotiate and to take further
  action as `requires_or_forbids` for conduct the court treated as undermining a landlord's consent.
  The legal reviewer reads that as the misreading the narrowed wording was meant to stop; the claim
  was saved by the combining rules, not the reading.
- The kit's labellers name a ground from a fixed list that mirrors the old rules. Only the
  disposition and whether the ground is a contract ground are used here.
