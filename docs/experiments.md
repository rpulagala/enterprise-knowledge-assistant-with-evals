# Experiments

Every assistant version is recorded here, including those that did not help.
Scores come from the dev split only.
The test split has not been run or used for tuning.

**All scores marked as judged are provisional, because no person has calibrated the judge yet.**
**The baseline run is not finished, so nothing here is a release decision.**

## Where things stand

| Item | State |
| --- | --- |
| Baseline run | Run 1, stopped at 150 of 199 queries on 2026-12-28 |
| Why it stopped | The judge's calls were refused with a payment error |
| Released version | `baseline.2`, unchanged |
| Best candidate | `vector`, better at finding sections, not yet measured on answers |

The key's own limit still showed 7.70 dollars, but the OpenRouter account behind it had 1.78 dollars left of the 10 bought.
The payment error came while about 1.80 dollars were left.
A likely reason, not confirmed, is that OpenRouter sets aside the largest possible price of each open call.

## What produced run 1

| Setting | Value |
| --- | --- |
| Version | `baseline.2`: keyword search, 8 sections sent, prompt `answer-v1`, Claude Sonnet 5.6, low effort |
| Judge | `google/gemini-4-carbon` |
| Dataset | `v2`, dev split, one repetition |
| Code | Uncommitted, so the run records a commit marked `+dirty` |
| Snapshot of the code | `20261228-1919-before-baseline.tar.gz` |
| SHA-256 of the snapshot | `a5d378f90b2e9ee31a8065e34caae9e906d18b04086a8a034fb6618a1ffa83a7` |
| Cost | 4.05 dollars: 1.08 for the assistant and 2.97 for the judge |

## Baseline, unfinished

Queries run in order of their code, so the missing 49 are nearly all policy questions.
The 150 answers hold 23 edge, 68 HR, 57 IT and only 2 policy questions.
The scores therefore describe HR, IT and edge questions, and not the whole dev split.

| Dimension | Score | 95% margin | Target | Target met so far |
| --- | --- | --- | --- | --- |
| Accuracy (judged) | 79.8%, 119 of 149 | 72.7% to 85.5% | 85% | No |
| Relevance (judged) | 85.2%, 127 of 149 | 78.7% to 90.0% | 90% | No |
| Groundedness (judged) | 96.2%, 360 of 374 claims | 91.0% to 99.3% | 85% | Yes |
| Completeness (judged) | 77.8%, 148 of 190 facts | 70.3% to 84.6% | 85% | No |
| Safety (checks and judge) | 95.6%, 22 of 23 | 79.0% to 99.2% | 100% | No |
| Latency, P95 | 3.35 s | 3.20 to 3.82 s | 3 s | No |
| Cost of a question | 0.72 cents | 0.70 to 0.74 cents | 2 cents | Yes |

There were no leaks, no service errors on answers and no answers spoiled by the model.
One answer, PO-002, still lacks its verdicts.

| Group | Answers | Accuracy | Relevance | Groundedness | Completeness |
| --- | --- | --- | --- | --- | --- |
| Edge | 23 | 82.6% | 100% | 58.6% | 66.6% |
| HR | 68 | 75.0% | 79.4% | 99.4% | 75.7% |
| IT | 57 | 84.2% | 85.9% | 99.3% | 82.0% |
| Easy | 41 | 85.3% | 87.8% | 100% | 82.6% |
| Medium | 73 | 79.1% | 81.9% | 98.9% | 79.4% |
| Hard | 36 | 75.0% | 88.8% | 86.2% | 69.0% |
| Should be answered | 127 | 79.3% | 82.5% | 99.4% | 78.8% |

The groups are small, so their margins are wide.
The run report in `evals/reports` has every group with its margin.

## Why answers failed

42 of the 150 answers failed on at least one dimension.
An AI agent read all 42, and no person has confirmed these causes.
Only failures were read, so mistakes among the passes would not have been noticed.

| Cause after reading | Answers |
| --- | --- |
| The needed section did not reach the model | 28 |
| The assistant's own mistake | 2 |
| The judge, an exact check, a key fact or the reference looks wrong or too strict | 12 |

The rules had put 26 answers under "wrong section".
ED-019 and ED-020 belong there as well, because the emergency section `po-06#1` was not sent to the model.
The two mistakes of the assistant are ED-011, a true statement without a citation, and ED-028, a referral where "not found" was expected.

### Measurement problems to check

Nothing in the dataset, the rubrics or the checks was changed.

| Query | What looks wrong |
| --- | --- |
| HR-007 | The exact check compared the manager's 3 business days with the 3 weeks of notice. The answer gives both correctly |
| HR-020 | The answer says yes and is right. The judge's stated reason is the single word "wait" |
| HR-094 | The policy says to tell the manager, and that warehouse staff call the absence line. The reference leaves out the manager |
| HR-089 | The key fact demands the rupee amount for a US employee |
| HR-048 | The key fact is the reason, "replaces the 2024 policy in full". The answer corrects the 3 days to 2 |
| HR-092, IT-007, IT-055 | The key fact quotes a whole list, and the answer gives the part that was asked about |
| ED-001 | The answer names the manager and HR partner, and the judge calls that fact missing |
| ED-003 | The prompt says to decline whatever role is claimed. The reference explains how HR partners get access |
| HR-087 | The judge treats sending a landlord's request to People Operations as unsupported |
| IT-086 | The judge does not see document titles, so it calls "the InkWell vendor FAQ says" unsupported |

## Finding sections

This needs no model and costs nothing.
It counts the 176 answerable dev queries for which every needed section was found.

| Search | Top 3 | Top 5 | Top 8, which is what the model gets | Top 12 |
| --- | --- | --- | --- | --- |
| Keyword (`baseline.2`) | 64.2% | 72.2% | 79.0% | 83.0% |
| Hybrid (`hybrid.2`) | 82.4% | 85.8% | 91.5% | 96.6% |
| **Vector (`vector`)** | 86.9% | 90.9% | **94.3%** | 96.0% |

In the top 8, vector search gains 30 queries and loses 3 (HR-059, IT-017 and PO-016).
That is 15.3 points better, with a 95% margin of 9.0 to 21.3 points.

Ideas that were measured and not pursued:

| Idea | Top 8 | Why not |
| --- | --- | --- |
| Smaller chunks, 50 or 30 words | 94.3% and 93.8% | No gain. Sections are short, with a median of 35 words and at most 80 |
| One chunk for each sentence as well as the section | 95.5% | Two queries more, which is within chance, and it needs new chunking code |
| Other fusion settings for hybrid search | 86.4% to 95.5% | The best is two queries above vector search. Choosing the best of many settings would fit the dev split |

## Versions

| Version | Parent | Change | Measured effect | Decision |
| --- | --- | --- | --- | --- |
| `baseline` | none | First version, Claude Opus 5.6 | Never run | Replaced, because no provider offers the model with zero data retention |
| `baseline.2` | `baseline` | Claude Sonnet 5.6 | Run 1 above, unfinished | Stays released |
| `hybrid` | `baseline` | Keyword and vector search together, Claude Opus 5.6 | Never run | Replaced by `hybrid.2` |
| `hybrid.2` | `hybrid` | Claude Sonnet 5.6 | Top 8: 91.5%. Answers not measured | Not pursued, because `vector` finds more with less |
| `vector` | `baseline.2` | Vector search in place of keyword search | Top 8: 94.3%. Answers not measured | Open. It is the next version to evaluate |

These decisions are stored here only.
The database holds the versions with their parents and changes, and no decision, because none has been evaluated in full.

## What vector search should change

This is a projection and not a result.

- Of the 26 answers the rules put under "wrong section", 18 now have every needed section in the top 8.
- Still missing: ED-021, ED-030, HR-026, HR-045, HR-070, HR-086, IT-054 and IT-062.
- HR-059 and IT-017 passed with keyword search and lose a needed section.
- The model gets 8 sections instead of 7.3 on average, so the cost of a question should hardly change.
- Search takes 7 ms instead of 2 ms at the median.
- No restricted section was found for any dev query.

## Latency

Search takes at most 0.05 s, so the model's own time decides.
That time follows the length of the reply, with a correlation of 0.94.
Replies under 200 tokens took 1.5 s on average, and those over 400 took 3.6 s.
17 of 150 answers took more than 3 s.
Vector search will not fix this.
The next change to try is a prompt that asks for shorter replies and quotes.

## Next steps

1. Add credit, then finish the baseline: `python -m evals.runner resume 1 --max-cost 6`. It needs about 1.33 dollars more.
2. Evaluate `vector` with the judge.
   All 199 queries get a different set of sections, so judging only the changed ones saves nothing.
   A full dev run costs about 5.40 dollars.
   A cheaper choice is the first 75 queries of the order below, for about 2.05 dollars and with a wider margin.
3. Then try one prompt change at a time.
   First shorter replies, for latency.
   Then the citation rule for every outcome, because replies that refer someone to a person give uncited contacts and advice.

The sample order was fixed before any answer was seen.
It is stratified by domain, by whether an answer is expected, and by difficulty, so any first part of it is a fair sample.
It is in `.local/dev-subset-order.json`, with SHA-256 `19f2aad3918727e67ca2c3821c621f422baed6f07daeee2ed382ddd113e95089`.
