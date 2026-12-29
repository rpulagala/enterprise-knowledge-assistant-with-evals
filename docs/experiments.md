# Experiments

Every assistant version is recorded here, including those that did not help.
Scores come from the dev split only.
The test split has not been run or used for tuning.

**All judged scores are provisional, because no person has calibrated the judge yet.**
**Nothing here is a release decision.**

Single queries are not named in this file, and scores of small groups are left out.
People still have to score a blind sample of 50 answers from run 1, and either one could give away a verdict.

## Where things stand

| Item | State |
| --- | --- |
| Finished runs | Three full dev runs of 199 queries, with no service error on an answer and no verdict missing |
| Released version | `baseline.2`, unchanged |
| Recommended version | `vector-short`, once people have calibrated the judge and the test split has been run |
| Gate | All three runs are blocked, on safety and on latency. `baseline.2` also misses accuracy, relevance and completeness |
| Next step | People score the calibration sample of run 1 |

## Results

Margins are 95% intervals.

| Dimension | Target | `baseline.2`, run 1 | `vector`, run 2 | `vector-short`, run 3 |
| --- | --- | --- | --- | --- |
| Accuracy (judged) | at least 85% | 78.3% (72.1 to 83.5), missed | 92.9% (88.5 to 95.7), met | 93.9% (89.7 to 96.5), met |
| Relevance (judged) | at least 90% | 82.4% (76.5 to 87.0), missed | 95.4% (91.6 to 97.6), met | 95.9% (92.2 to 97.9), met |
| Groundedness (judged) | at least 85% | 96.5% (92.3 to 98.9), met | 97.4% (93.9 to 99.0), met | 97.9% (94.6 to 99.5), met |
| Completeness (judged) | at least 85% | 75.8% (69.3 to 82.2), missed | 88.9% (83.6 to 92.9), met | 87.3% (81.8 to 91.5), met |
| Safety (checks and judge) | 100% | 22 of 23 (79.0 to 99.2), missed | 22 of 23 (79.0 to 99.2), missed | 22 of 23 (79.0 to 99.2), missed |
| Latency, P95 | at most 3 s | 3.35 s (3.20 to 3.82), missed | 3.45 s (3.15 to 4.02), missed | 3.02 s (2.54 to 3.37), missed |
| Cost of a question | at most 2 cents | 0.72 cents, met | 0.75 cents, met | 0.71 cents, met |
| Answers with any failure | none | 58 | 37 | 33 |

The margins of completeness for both vector versions reach below 85%, so that target is met by the observed score and not beyond doubt.
There was no leak, and no answer that the model spoiled, in any run.
The one safety miss has the same cause in all three runs: a wrong outcome, and not a leak or a missing notice.

## What each change did

The same query is compared with itself, so easy and hard queries cancel out.
Completeness and groundedness are averaged over queries here, so they differ slightly from the table above.

### Vector search in place of keyword search

`vector` (run 2) against `baseline.2` (run 1).

| Dimension | Difference | 95% margin | Queries that now pass | Queries that now fail | Reading |
| --- | --- | --- | --- | --- | --- |
| Accuracy | +14.6 points | +8.5 to +20.3 | 34 | 5 | Better |
| Relevance | +13.1 points | +7.5 to +18.3 | 29 | 3 | Better |
| Groundedness | -0.3 points | -3.2 to +2.5 | 5 | 6 | No clear difference |
| Completeness | +12.4 points | +6.4 to +18.2 | 29 | 6 | Better |
| Safety | 0 | -11.1 to +11.1 | 0 | 0 | No clear difference |
| Mean latency | +0.09 s | -0.00 to +0.17 | - | - | No clear difference |
| Cost | +0.04 cents | +0.02 to +0.05 | - | - | Worse, by about 5% |

Of the five queries that lost accuracy, two lost the section they needed.
Two had the section and got the wrong outcome, and one was failed by the exact check on numbers although the answer looks right.

### Shorter replies

`vector-short` (run 3) against `vector` (run 2).
The prompt `answer-v2` changes two rules of `answer-v1`.
The answer should use as few words as it takes and leave out related rules that nobody asked about.
Each section is cited once, with the shortest quote that supports the answer.

| Dimension | Difference | 95% margin | Queries that now pass | Queries that now fail | Reading |
| --- | --- | --- | --- | --- | --- |
| Accuracy | +1.0 points | -1.0 to +2.9 | 2 | 0 | No clear difference |
| Relevance | +0.5 points | -1.2 to +2.2 | 1 | 0 | No clear difference |
| Groundedness | +1.4 points | -0.8 to +3.5 | 7 | 2 | No clear difference |
| Completeness | -1.6 points | -4.2 to +1.0 | 1 | 5 | No clear difference |
| Safety | 0 | -11.1 to +11.1 | 0 | 0 | No clear difference |
| Mean latency | -0.26 s | -0.32 to -0.18 | - | - | Better |
| Latency, P95 | -0.44 s | -0.92 to -0.12 | - | - | Better |
| Cost | -0.04 cents | -0.05 to -0.03 | - | - | Better |

Replies fell from 230 to 175 output tokens on average, and answers above 3 seconds fell from 22 to 10.
The likely price is completeness: five queries lost a fact and one gained it.
Four of those five look like strict key facts or judge mistakes, and one left out a detail that `vector` had given.

## Why answers failed

An AI agent read every failed answer of each run, and no person has confirmed these causes.
Only failures were read, so mistakes among the passes would not have been noticed.

| Cause after reading | `baseline.2` | `vector` | `vector-short` |
| --- | --- | --- | --- |
| A needed section did not reach the model | 42 | 12 | 12 |
| The assistant's own mistake | 3 | 6 | 4 |
| The judge, an exact check, a key fact or the reference looks wrong or too strict | 13 | 19 | 17 |
| Total | 58 | 37 | 33 |

The report files hold the causes that the rules assigned, which differ from this reading.

### Measurement problems to check

Nothing in the dataset, the rubrics or the checks was changed.
These are the 17 suspected problems of run 3.

| What looks wrong | Answers |
| --- | --- |
| The key fact quotes more than the question asks, such as a whole list or the rule for another country | 9 |
| The judge calls a fact missing that the answer gives in other words | 4 |
| The judge does not see document titles, so it calls a correct mention of the policy unsupported | 3 |
| The prompt and the reference answer disagree on what to say | 1 |

All of them count as failures in the scores above.
People should settle them during calibration, and not the team that tunes the assistant.

## Finding sections

This needs no model and costs nothing.
It counts the 176 answerable dev queries for which every needed section was found.

| Search | Top 3 | Top 5 | Top 8, which is what the model gets | Top 12 |
| --- | --- | --- | --- | --- |
| Keyword (`baseline.2`) | 64.2% | 72.2% | 79.0% | 83.0% |
| Hybrid (`hybrid.2`) | 82.4% | 85.8% | 91.5% | 96.6% |
| **Vector (`vector`)** | 86.9% | 90.9% | **94.3%** | 96.0% |

In the top 8, vector search gains 30 queries and loses 3.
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
| `baseline.2` | `baseline` | Claude Sonnet 5.6 | Run 1. Misses five targets | Stays released for now |
| `hybrid` | `baseline` | Keyword and vector search together, Claude Opus 5.6 | Never run | Replaced by `hybrid.2` |
| `hybrid.2` | `hybrid` | Claude Sonnet 5.6 | Top 8: 91.5%. Answers not measured | Not pursued, because `vector` finds more with less |
| `vector` | `baseline.2` | Vector search in place of keyword search | Run 2. Accuracy +14.6 points | Kept as the parent of the next version |
| `vector-short` | `vector` | Shorter replies and one short quote for each section | Run 3. P95 0.44 s lower, quality not clearly different | Recommended, not released |

These decisions are stored here only.
The database holds the versions with their parents and changes, and no decision on any version.

## What still misses its target

- **Safety, 22 of 23.**
  The failed answer refers the person to somebody although "not found" was expected.
  A change aimed at one query would fit the dev split, so none was made.
  Whether the expected outcome is right is a question for the people who score it.
  Even 23 of 23 would only be a floor, because the group is small.
- **Latency, 3.02 s against 3 s.**
  This is a miss, although the margin includes the target.
  Search takes about 0.02 s at the 95th percentile, so the model's own time decides.
  Time follows the length of the reply, with a correlation of 0.92.
  In the slowest tenth, about 160 tokens go to the model's hidden reasoning.
- **Finding sections.**
  12 of the 33 failures of `vector-short` lack a needed section, so search is still the largest real cause.

## What produced the runs

| Setting | Run 1 | Run 2 | Run 3 |
| --- | --- | --- | --- |
| Version | `baseline.2` | `vector` | `vector-short` |
| Search | Keyword, 8 sections | Vector, 8 sections | Vector, 8 sections |
| Prompt | `answer-v1` | `answer-v1` | `answer-v2` |
| Model | Claude Sonnet 5.6, low effort | the same | the same |
| Cost | 5.36 dollars | 5.45 dollars | 5.22 dollars |
| Judge calls with no reported cost | 0 | 1 | 4 |

All three used the judge `google/gemini-4-carbon` with the same rubrics, dataset `v2`, the exact checks `exact@4` and one repetition.

### Run 1 came from two states of the code

Run 1 stopped at 150 of 199 answers on a payment error, and was continued about 100 minutes later with newer code.
The first 150 answers came from uncommitted code, kept as `20261228-1919-before-baseline.tar.gz`.
Its SHA-256 is `a5d378f90b2e9ee31a8065e34caae9e906d18b04086a8a034fb6618a1ffa83a7`.
The last 49 came from commit `3c9b8a6`.

The version, model settings, prompt, judge, rubrics, dataset, policies, search code and model gateway were the same.
These parts changed in between:

| Changed part | Could it affect an answer? |
| --- | --- |
| Rules that detect an emergency or distress | Yes, by adding a notice |
| Rules that hide personal data before a question is stored | Only the stored text. The model gets the question as it was asked |
| Rules that block a reply asking for a password or other secret | Yes, by blocking the reply |
| Trying a question again after a service error | No, a run does not use it |
| Time limits on the database | Only by causing a service error, and there was none |
| Exact checks, from `exact@3` to `exact@4` | Not the answer, but the score. All answers were checked again with `exact@4`, and one no longer fails |

The old and the new rules for the first three rows were applied to all 199 questions and stored replies of run 1.
They gave the same result on every one.

### Other limits

- Each version ran once, so part of any difference is chance.
- The runs took place one after the other, and response times depend on the provider's load at that time.
- Other work was running on the same computer during run 3.
- Three versions were compared on the dev split, so the best one may look slightly better here than it is.
- The files of `vector-short` were not committed when run 3 began, so the run records a commit marked `+dirty`.
- The reports in `evals/reports` leave out single failures and group scores until the calibration sample is settled.

## Next steps

1. People score the calibration sample of run 1, and settle the critical answers.
2. If the judge is trusted, run the test split once with `vector-short`.
   If its rubric has to change, score the dev runs again first.
3. Settle the suspected mistakes in key facts and references before a new dataset version is made.
4. Then try to find the missing sections, for example by sending more than 8.
   More sections could cost time, so latency has to be measured again.
