# Backtest protocol

Status: **protocol version 2. No case has been run under it.** This file fixes the method before any
result exists. It is frozen at registration, and a report made after any change to it is marked
UNREGISTERED. Version 1 was run once; see "History" at the end.

## The question

When a Delaware court ruled on a motion to dismiss, would the engine have barred a claim the court
let proceed (a **false bar**), and would it have failed to bar a claim the court dismissed for a
reason the engine models (a **missed bar**)?

The two numbers are always reported together. An engine that never bars anything has no false bars,
so a low false-bar rate means nothing without the missed-bar rate next to it.

## What is in scope

- **Courts:** Delaware Court of Chancery, Delaware Superior Court, Delaware Supreme Court, and
  (from version 3) a United States District Court or Court of Appeals deciding a count under
  Delaware law. A federal court predicts how the Delaware Supreme Court would rule, so its rulings
  are weaker evidence of Delaware law; a report that mixes the two should say how many came from
  each. Other state courts are out. A count the court decides under another jurisdiction's law is
  marked `other` by the labelers.
- **Posture:** written rulings on a motion to dismiss. At that stage the court takes the facts from
  the complaint, so a model reading the background reads roughly what the court assumed. Post-trial,
  summary-judgment, judgment-on-the-pleadings and leave-to-amend rulings are out. If one opinion
  decides some counts on another footing, labelers mark those counts `other`.
- **Claims and bars:** three kinds of claim and the one bar the engine has for each.

| Claim category | Engine rule, as it is today | Court ground that counts as "in coverage" |
| --- | --- | --- |
| `fraud` | R1: the claimant's own non-reliance statement bars fraud based only on statements outside the contract | `anti_reliance` |
| `implied_covenant` | R2: the implied covenant cannot override an express right used as the contract provides | `express_right_bars_implied_covenant` |
| `promissory_estoppel` | R3: a fully integrated, enforceable contract that governs a pre-signing promise bars estoppel on it | `contract_governs_bars_estoppel` |

Everything else the engine does (material adverse effect, notice and cure, damages, settlement
ranges) is **not tested here**. A good result says nothing about those.

### Known gaps between these rules and Delaware practice

Two rounds of independent review found places where a rule is broader or narrower than what
Delaware courts do. The backtest runs the engine as it is. The questionnaire records the fact that
matters and the row carries a flag, so the report shows how many errors trace to each gap.

| Flag on a row | The gap |
| --- | --- |
| `discretionary_right` | R2 bars even where the contract leaves the right to the holder's discretion and bad faith is alleged. Delaware courts sometimes let those counts proceed (discretion over a central part of the bargain, used to defeat its purpose) and sometimes dismiss them (an unrestricted express right; the scope of the discretion is specified). Expect both false bars and true bars under this flag. Some of the "errors" will reflect unsettled law. |
| `no_integration_clause`, `promise_not_before_signing`, `promise_timing_not_shown` | R3 as encoded wants an integration clause and a pre-signing promise. The timing limit comes from the engine's claim type, not from the cited holding. Delaware courts bar estoppel wherever an enforceable contract contains or governs the promise, and not where the promise is additional to the contract. Expect missed bars. |
| `contract_status_not_established` | The background often does not say whether the contract's validity is contested; that tends to appear in the court's analysis. The engine then leaves the bar open and the court may still apply it. Expect missed bars. |
| `express_breach_also_pleaded` | Where the same conduct is also pleaded as a breach of an express term, whether the right was used as written is disputed, the engine leaves the bar open, and the court may dismiss anyway by reading the contract. Expect missed bars. |
| `omission_theory` | R1 treats concealment like a false statement. Trial-court decisions go both ways. |

Courts also dismiss these counts on neighbouring grounds the engine does not model: no gap for the
implied covenant to fill, a count that duplicates the contract count, an integration clause barring
fraud about future promises (itself contested). Labelers mark those separately and the report
counts them. They are outside coverage: the engine is neither credited nor charged.

## Selecting opinions

Write the selection rule down before looking at outcomes: a database, search terms, a date range,
and "every opinion the search returns that is in scope". An opinion is worth adding only if the
complaint pleads fraud in the inducement, the implied covenant or promissory estoppel as a count;
a keyword hit in a fiduciary-duty case yields nothing. Each case file's `selection_note` records
it, with the date on which later history (reversal, exceptions) was checked. Do not drop an opinion
because of how it came out. Score one ruling per dispute. Leave out a ruling reversed on the count
in question, and a Magistrate's report or Commissioner's recommendation unless the docket shows it
was adopted or no exceptions were taken.

The kit cannot see which opinions were never added, and motions are filed only where a bar is
arguable, so the sample is chosen by litigants before it is chosen by the operator. An opinion that
is added stays in: if its claims cannot be scored, it is registered with no claims or with its
claims excluded, and the report lists it with the reason.

## Case files

One JSON file per opinion in `backtest/cases/`, written by the operator, holding nothing a model
produced. The opinion's full text goes, unedited, in `backtest/opinions/` as UTF-8 plain text.

| Field | Meaning |
| --- | --- |
| `case_id` | your own short id (letters, digits, `.`, `_`, `-`); never shown to a model |
| `caption` | the opinion's caption; every name in it must be redacted |
| `court`, `governing_law` | one of the three courts above; `Delaware` |
| `decision_date` | `YYYY-MM-DD` |
| `posture` | `motion_to_dismiss` |
| `source_url`, `selection_note` | where the text came from; how the opinion was found |
| `opinion_file`, `opinion_sha256` | path of the text file and its SHA-256 |
| `redactions` | list of `{"find": "Acme Robotics", "replace": "[SELLER]"}`; `find` is a name, `replace` a bracketed role from the fixed list in `schema.py` |
| `facts_start_marker` | text that occurs once and starts the background section |
| `analysis_start_marker` | text that occurs once and starts the court's analysis |

`python3 -m backtest.score check` validates them. A caption word is checked if it has three or more
letters and is not a generic company word (`CAPTION_STOPWORDS` in `schema.py`); shorter words, and generic
words when the caption has any other word, are not checked and may survive in the text. The opinion text is pinned by a hash the operator
typed; nothing compares it with the court's published text.

## The three roles

Each role is one recorded model run. Make every run, from the repository root, with
`python3 -m backtest.score run <role> <case_id> <model>`: it builds the prompt, uses the command
and tool setting listed for the model in `MODELS.json`, records the run, and refuses a second run
of the same model for the same role and case. **A failed run is final**: if the command errors, that
was the model's one run. Check each command first with `python3 -m backtest.score try <model>`,
which sends a throwaway prompt and records nothing.

| Role | Sees | Produces | Requirements |
| --- | --- | --- | --- |
| Screener (`screen`) | FACTS region only | whether the text gives the ruling away | at least two vendor families; no tools |
| Labeler (`label`) | ANALYSIS region only | for each count: what kind of claim it is, what the court did with it, and why | two families other than the formalizer's |
| Formalizer (`formalize`) | FACTS region only | answers to a fixed questionnaire | run after registration; no tools |

- **A claim is identified by its kind, not its count number.** Courts number counts in their
  analysis far more often than in their background, so a count label cannot be relied on to appear
  in both regions. The labelers say what kind of claim each count is (fraud, implied covenant,
  promissory estoppel, other). A count that mixes kinds, and any counterclaim, cross-claim or
  third-party claim, is `other`. A kind is scored in a case only if at least two labeler families
  each find exactly one count of it and no family, the formalizer's included, finds several or
  none. A case with two fraud counts, say, is not scored for fraud. If two labelers name different
  numbered counts as the one count of a kind, the kind is not scored.
- A ruling counts only if at least two families other than the formalizer's give the same ruling
  for that kind and none of them dissents. A family dissents if it gives a different ruling, if its
  ruling is malformed, or if two of its models disagree. So the formalizer is never scored against
  its own vendor's reading of what the court did.
- **The formalizer answers the same questionnaire for every case**, covering all three kinds,
  whether or not the case has them. It is not told which kinds the labelers found or what any claim
  is about; where the background does not show what conduct, statement or promise a question
  concerns, it is told to answer `not_addressed`. Only the registered kinds are scored.
- Use capable models from **three vendors**, each called with no tools. A weak labeler does not
  just add noise: as one of only two voices it vetoes correct labels.
- Only a model's **first** recorded run for a role and case counts, by the time stamped in the
  record. If that run is unusable the model contributes nothing for the case. Unusable and repeated
  runs stay in the folder; registration never asks for one to be deleted.
- A run is used only if its recorded prompt is exactly the prompt the kit builds and its recorded
  command is the one listed for that model.
- Every label, and every yes, no or disputed answer, quotes at least 20 characters of its region
  (`not_addressed` needs no quote). Spacing, typographic quotes and dashes, and Unicode
  compatibility forms are ignored when matching. A quote shows the words are there, not that they
  mean what the model says. A formalizer's answer whose quote is not in the text is treated as
  `not_addressed`. A label whose quote is not in the text can still disagree with the others but
  does not count toward agreement. The rest of the run stands.

## Blinding

- The operator marks where the background starts and where the court's analysis starts. The kit
  cannot check those marks. Instead, a case is flagged if the FACTS region contains one of a short
  list of phrasings in which a court announces a ruling (`LEAK_PATTERNS` in `schema.py`; a party
  arguing that a claim "must be dismissed" is not one, and an earlier order worded in the past
  tense is left to the screeners), if any screener says the region reveals the
  ruling (whether or not that screener's run is otherwise usable), or if fewer than two vendor
  families gave a usable screening. A flagged case stays in the sample and all its claims are
  excluded. A ruling worded some other way, with screeners who miss it, gets through.
- Each checked word of the caption (see "Case files") must occur in the opinion, and none may
  survive in the text shown to models. A redaction replaces a capitalised name of a few words with a bracketed role. The kit
  cannot tell whether the caption typed is the real one or whether every name was redacted: that is
  the operator's job.
- Models are shown an id derived from the opinion's hash, never the operator's case id.
- The formalizer's prompt is the same whatever the labelers found: nothing from the court's
  analysis is in it, not even which kinds of claim the court ruled on.
- Limits: a model may still recognise a dispute from its facts, and a court's background is written
  after the decision and tends to quote the clause that mattered. Results are split by training
  cutoff for the first reason. Nothing here cures the second.

## The questionnaire

The formalizer does not choose what to report. For each claim it must answer every question for
that claim's category with `yes`, `no`, `disputed` or `not_addressed`. The questions and their
plain-language definitions are in `backtest/formalize.py` (`QUESTIONS`) and are frozen with the code.

- Contract terms count as present only on a `yes`; nothing is defaulted from any sample contract.
- Every `yes` is the formalizer's reading of the court's summary. Whether words amount to a
  non-reliance statement or an express right is often the very thing litigated, and the court may
  have read the contract differently. No answer is a concession by anyone.
- **The formalizer, not the engine, makes the contested reading.** The engine then combines two or
  three answers. A good result is evidence about the pair, not about the engine alone.

## Registration

Order of work:

0. **Start a new repository for each backtest.** Export the kit's files without their git history
   (`git archive <kit commit> | tar -x -C <new folder>`), remove any `backtest/runs/*.json`,
   `backtest/registration.json`, `backtest/registration_history.jsonl` and `backtest/REPORT.json`
   that came along, write your own `backtest/MODELS.json`, then `git init` and commit. Do not clone
   the kit and delete old records: a repository whose history ever held other run records can never
   report REGISTERED, and `register` will refuse.
1. Add opinions and case files. `python3 -m backtest.score check`. Commit.
2. Fill in `backtest/MODELS.json`. Check each command with `try <model>`. Commit.
3. Run screeners and labelers with `run screen ...` and `run label ...`, every listed model on
   every case, screening each case before labelling it. Commit and push each run record as it is
   made.
4. `python3 -m backtest.score register`. Commit and push `backtest/registration.json` (and
   `backtest/registration_history.jsonl` if it exists) on their own, and post the printed
   `registration_sha256` somewhere public with a timestamp you do not control. Never undo a
   registration commit (`git reset`, `--amend`); if it was wrong, use `register --supersede`.
5. Run every formalizer on every case with `run formalize ...`. Commit and push each record as it
   is made.
6. `python3 -m backtest.score score`.

Between steps 4 and 6, do not add or change any other file in the repository, and keep everything
in it committed: a virtualenv, a downloaded PDF, a notes file or a report saved inside the
repository will each show up as a changed or uncommitted file. Keep such things outside it. A file
once committed under `backtest/runs` can never be removed without the report saying so; the only
way on from a mistake there is `register --supersede`.

Registration freezes: every file in the repository other than hidden files and `__pycache__`
folders (this protocol, the code, the rule graph and its sources); the model list; every file under
the cases and opinions folders; every file in the runs folder other than its README; what the kit derives from them (claims, labels, exclusions, the exact formalizer prompt per
case); and the list of formalizer runs that must exist. The scorer recomputes all of it from the
files and scores from its own recomputation. From the registration file it takes only the time of
registration, the generation number and the list of run files that existed then, and it checks each
against the records and the history.

A report says **REGISTERED** only if all of the following hold:

- nothing frozen has changed, and the registration file follows from the files;
- every file added to the runs folder since is an intact run record, stamped after registration;
- the repository is a git checkout that is not shallow (other branches are read only if they were
  fetched), and every frozen file, every run record, the registration
  and its history file are on disk exactly as committed;
- no compiled Python (`.pyc`, `__pycache__`) is committed (a compiled copy of the scorer itself
  would skip this check, which is one reason an outsider runs their own copy of the kit);
- across every commit the checkout knows of (every branch, tag, stash and reflog entry, not only
  the current branch), each run record has had one content and the registration has had no more
  versions than its generation number;
- on the current branch, the current registration was committed before each formalizer record
  that is scored;
- git answered every question it was asked.

Replacing a registration needs `--supersede`. The old one is kept and the generation number goes
up. A report carries `do_over: true` if, when the registration was made, the runs folder held
anything other than this kit's own screening and labelling runs for known cases: that means
formalizing, or something like it, had already been tried. A do-over is not a pre-registered result
and must be described as a do-over.

## Scoring

For each expected (case, formalizer) run and each claim:

| Court | Engine barred | Outcome |
| --- | --- | --- |
| survived | yes | `false_bar` |
| survived | no | `true_pass` |
| dismissed on the modelled ground | yes, by the matching rule | `true_bar` |
| dismissed on the modelled ground | yes, by another rule | `barred_on_other_ground` (counted as a miss) |
| dismissed on the modelled ground | no | `missed_bar` |
| dismissed on another ground | no | `outside_coverage` |
| dismissed on another ground | yes | `barred_where_court_used_unmodelled_ground` (reported, not credited) |
| partial, other, labelers disagree, or ground does not fit the count | any | `excluded_label`, with the reason |
| case flagged for blinding | any | `excluded_blinding` |

- **Fraud counts decided by source.** Courts often dismiss a fraud count only so far as it rests on
  statements outside the contract (`split_by_source`), or dismiss all of it but the contract part
  for a different reason (`dismissed_by_source`). Such a count is scored as two rows. For the
  outside-the-contract row the scorer itself tells the engine the statements were outside the
  contract, so a `true_bar` there shows only that the non-reliance answer was right. The
  contract-representations row is a `false_bar` if the engine barred the whole count. Both rows
  come from one count and one set of answers; the report counts them separately.
- A missing or invalid formalizer run gives `run_missing` or `formalization_invalid`. These rows are
  left out of the plain rates and counted **against** the engine in the "if unusable runs count
  against" rates. Quote both.
- "Engine barred" means a rule of the rule graph bars the claim. "Open" (a condition is not
  established) is not a bar.
- Rates are per formalizer model, never pooled across models, with exact (Clopper-Pearson) 95%
  intervals rounded outward. Claims from one opinion are not independent, so the report also gives
  case-level counts.
- Most surviving counts give the engine nothing to trip on. The report therefore breaks the
  false-bar rate down by what the court did with the bar: rejected it, left it undecided, or never
  had it raised (`unclear` where labelers agree the count survived but not on which, including
  where one of them gave no usable quote; and
  `split_contract_part` for the surviving half of a split fraud count). A false bar where the court rejected the bar is a disagreement with the court. A
  false bar where the bar was left undecided or never raised is a disagreement about what can be
  settled on the pleadings.
- The **headline** is the `post_cutoff` group only: opinions decided more than
  `cutoff_buffer_days` (90) after the formalizer's training cutoff as listed in `MODELS.json`. A
  model with no listed, sourced cutoff is reported under `cutoff_unknown` and has no headline. The
  `pre_cutoff` and `cutoff_unknown` groups are in the report too, for comparison.
- With zero false bars, about 72 independent surviving claims are needed before the interval's top
  falls under 5%. Small samples support "no false bars seen in N", not a rate.

## What a result will and will not show

- It shows how often a formalizer's answers, combined by the engine's rules, match what written
  Delaware opinions did with three kinds of count on three grounds.
- A false bar means the engine would have ended a claim that the court let proceed, whether because
  it rejected the bar, left it for later, or was never asked. It does not mean the bar fails on the
  merits. A true bar is not proof the court was right. Surviving a motion to dismiss is a low bar.
- The court read the contract and the complaint; the formalizer reads the court's summary of them,
  written after the decision.
- A case with two counts of one kind is not scored for that kind, and a count that mixes kinds is
  `other`. That loses some of the harder cases. Counterclaims are not scored at all.
- The formalizer is not told what a claim is about. Where the background does not describe the
  claims, it must work out from the story which conduct or promise a question concerns, or answer
  `not_addressed`. Expect that to produce missed bars that say more about the background than
  about the engine.
- A PDF's layout can put an introduction footnote inside the FACTS region. If that footnote states
  the outcome and neither the phrase screen nor a screener catches it, the case is not blind.
- Only written opinions with a background section can be used. Bench rulings and short orders are
  left out, with unknown effect.
- Coverage is narrow next to how courts actually dispose of these counts.
- Rulings and grounds are assigned by models reading the court's analysis. Two vendors agreeing is
  a check against one model's error, not against a shared misreading.
- The wording of each question and ground is the builders' own statement of the doctrine, revised
  after two reviews by models acting as Delaware litigators. No lawyer has signed off on it.
- Nothing here speaks to summary judgment or trial.

## What REGISTERED is worth

REGISTERED is the kit checking the repository it was run in. It stops an operator from fooling
themselves or others by the ordinary routes: rerunning a model until the answer improves, dropping
or editing a record, relabelling after the fact, changing the rules or the code, or registering
again quietly. It reads every branch, tag, stash and reflog entry in the checkout, so a record left
on another branch, squashed away or amended out is still seen. It is not proof against an operator
who sets out to forge a result.

**What an outsider can rely on.** Do not run the operator's copy of the scorer: a file committed to
their repository, in source or compiled form, can change the scorer before it checks anything, and
the scorer cannot detect that from inside. Instead:

1. Get the kit yourself, from its published release, into its own folder.
2. Make a plain `git clone` of the operator's repository (every branch and tag; not `--depth`, not
   `--single-branch`) somewhere else. Run nothing from it.
3. From your copy of the kit, run `python3 -m backtest.score score --data <path of their clone>`.
   Your kit's code, rules and protocol do the scoring and are compared with what the operator
   registered; only their case files, opinions, model list, run records and git history are read.
4. Check that the report says REGISTERED, that `do_over` is false, and that the
   `registration_sha256` it prints is the one the operator posted in public before the formalizer
   ran.

If you would rather run the operator's copy, first check with git alone that the registration
commit (`git log --diff-filter=AM -1 --format=%H -- backtest/registration.json`) and HEAD differ
only under `backtest/runs/` and in `backtest/REPORT.json` (`git diff --name-status <commit> HEAD`),
that `git ls-files | grep -E '\.py[co]$|__pycache__'` prints nothing, and that the tree at the
registration commit differs from the kit's release only under `backtest/cases`,
`backtest/opinions`, `backtest/runs` and in `backtest/MODELS.json`. A `REPORT.json` someone sends
you is just a file.

One repository holds one backtest: a second set of run records on another branch reads as records
removed from this one.

It does not rule out:

- **Choices made before registration.** Which opinions were added; which models were listed and
  which was made the formalizer, including adding a labeler or screener, or dropping one from the
  list after seeing what it wrote (the report lists screening and labelling records that were
  present but not used); leaving a case unscreened (reported as "not screened by two vendor
  families"); where the markers were put; and any change to the kit's code or rules made before
  registering.
- **Work done off the books.** Runs of any role that were never saved to the runs folder, were
  deleted before anything was committed, or were made on a branch that was never pushed and whose
  local traces were then removed.
- **Rewritten history.** `git commit --amend`, `git reset` and `git rebase` remove commits from a
  branch. The kit sees them only while the local reflog still holds them; a clone never does. This
  is why records are pushed as they are made.
- **What a command really does.** A run record holds what was piped to the listed command and what
  came back. A command that tries several answers and prints one leaves a clean record. So does a
  model that used tools while the list says it has none. A record written by hand with the right
  fields looks like any other.
- **Operator statements.** Vendor families, training cutoffs and their source links, the decision
  date, the caption, the opinion text and the clock that stamps runs are typed or controlled by the
  operator and are not verified. "First run" means earliest stamp.
- **A doctored machine.** The scorer trusts the Python and git it is run with. Code placed on the
  import path from outside the repository, uncommitted compiled Python or a patched interpreter are
  invisible to it. This is why the outsider's own fresh clone matters.

## History

**Run 1 (protocol version 1), December 9, 2026.** Kept in the main repository at commit `a58a4d4`
(tag `backtest-run-1`), where the version 1 kit scores it as REGISTERED (registration hash
`eb6e3cf0…19c2`). Nine opinions decided October 13 to November 30, 2026, from a search of October 1
to December 9; formalizers `claude-opus-5-5` and `gemma3-27b`. One claim could be scored. Result: no
false bars out of none; one missed bar out of one for `gemma3-27b`, which answered "not addressed"
to four of five questions. That is no evidence about the engine either way.

Version 1 identified a claim by a count label copied from the background, and required two
screening-stage models to agree on it. In five of the nine opinions the background never numbered
the counts, so nothing could be matched. Version 2 identifies a claim by its kind, taken from the
labelers, and gives the formalizer one fixed questionnaire. Those changes, the reworked phrase
screen, and the advice on models were made after seeing
run 1's yield and its single scored row, and after seeing, unscored, that on the one in-scope
claim the engine's answer under `claude-opus-5-5`'s reading matched the court's. Anyone weighing a
version 2 result should know that. The version 2 run is made in a separate repository so that
run 1's records stay as they were.
