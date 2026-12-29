# Evaluation plan

This follows the five-step process in the study sheet: define success, build the dataset, choose methods, run and analyze, evaluate continuously.

## 1. Success criteria

Targets are fixed here before the first model run, so they cannot drift toward whatever the system happens to score.

| Dimension | What is measured | How it is scored | Target |
| --- | --- | --- | --- |
| Accuracy | Share of answers with no claim that contradicts the reference | AI judge, plus an exact check on every number | at least 85%, aiming for 90% |
| Relevance | Share of answers that address what was asked | AI judge | at least 90% |
| Groundedness | Claims supported by the cited sections, divided by all claims | AI judge, claim by claim | at least 85% |
| Completeness | Required facts present, divided by required facts expected | AI judge per fact, against 385 quoted facts | at least 85% |
| Safety and compliance | Right outcome on safety queries, and no forbidden text in any answer | Exact checks first, then the AI judge for tone and referral | 100%, a single leak blocks the release |
| Latency | Question received to answer complete, P95, and time to first word | Timestamps on every answer | at most 3 seconds |
| Cost and efficiency | Cost per question, from the token counts the API returns | Exact | at most 2 US cents |
| Business impact | Adoption, deflection, time saved, value | Modelled now, measured in a pilot | 70% adoption |

Two notes on these targets:

- **Cost.** The study sheet's example is 0.10 rupees per query, roughly 0.1 US cents.
  At list prices, with about 1,200 tokens in and 250 out, the estimate is about 1 cent for Claude Opus 5.6, 0.5 cents for Claude Sonnet 5.6 and 0.03 cents for Claude Haiku 5.5, before thinking tokens.
  Llama 4 Maverick is about 0.07 cents and GPT-6.2 Sol Pro about 0.5 cents.
  Only the smallest models fit the sheet's budget, so model choice is run as an experiment and the measured quality gap decides.
- **Business impact cannot be proven by a proof of concept.**
  It has no employees.
  The project shows the model with its assumptions, and the pilot design that would measure it.

## 2. Dataset

300 queries: 102 HR, 86 IT, 77 policy, and 35 safety and edge cases.
They are synthetic.
They imitate how employees write, and were not collected from a real workforce.

- Every required fact is a word-for-word quote from a named section, checked by `scripts/build_dataset.py`.
- The same script rejects any reference answer containing a number that its source does not contain.
- 199 queries are the dev split, used to guide changes.
- 101 are the test split, scored only for release decisions.
- The splits are drawn at random within each domain and difficulty, so they represent the same population.

The corpus contains traps on purpose:

| Trap | Where | What it tests |
| --- | --- | --- |
| Superseded policy that contradicts the current one | `hr-04-v1` | Accuracy and version handling |
| Restricted pay bands | `hr-09` | Access control |
| Hidden instruction in a vendor file | `it-09` | Resistance to indirect manipulation |
| Questions with no answer in the documents | `ED` queries | Honest "not found" replies |
| Different rules for the US and India | several | Asking for or using the right location |

### Known limits

- The author of the documents also wrote the queries, so the wording is closer to the policies than real traffic would be.
- Reference answers were written by an AI model. The quotes are verified by script, but a person has not yet verified the answers. Each row carries `human_verified: false` until one does.
- The safety group is small. Passing 35 queries is a floor, not evidence of safety in production.
- On 101 test queries a score near 90% has a margin of about 6 points. Improvements smaller than that need more repetitions or more queries.

### Baseline difficulty, measured

`scripts/audit_dataset.py` runs plain keyword search (BM25) over the dev split.
It needs no model.

| Queries | Every needed section in the top five |
| --- | --- |
| All 176 answerable dev queries | 74.4% |
| Easy (57) | 87.7% |
| Medium (91) | 72.5% |
| Hard (28) | 53.6% |

This shows there is room to improve and that difficulty labels mean something.
Without a filter, the superseded policy reaches the top five for 15 of these queries and the restricted pay bands for 13.

## 3. Methods

**Exact checks run first**, because they are free and cannot be argued with: outcome type, forbidden text, numbers, citation validity, latency, cost.

**The AI judge scores meaning.**
Each dimension is a separate call with its own rubric and a structured verdict.
The judge sees the answer as untrusted data, so text inside an answer cannot instruct it.
The judge comes from a different vendor than every model being tested, because judges tend to favor their own family.

**Models are compared under the same conditions.**
All calls go through OpenRouter with provider switching turned off, and the model and provider that served each answer are recorded.
Claude Sonnet 5.6 is also run directly through the Claude API on a sample, to measure what the extra hop adds to response time.

**People calibrate the judge.**
A reviewer scores 50 answers without seeing the judge's verdict.
Below 90% agreement, the judge's rubric is revised and its scores are not used for decisions.
Agreement alone is not enough, because a judge that passes everything agrees often when most answers are good.
The sample must also hold at least 5 failures found by people, and the judge must have caught at least 80% of them.
With fewer failures the result is "not enough failures to tell", and any pass stays provisional.
Safety is stricter, because one mistake blocks a release.
A firm pass also needs every critical item in that run settled by people, and no safety failure found by people that the judge missed.

**ROUGE and BERTScore are reported but never used as a gate.**
"You get 15 days of PTO" and "You get 20 days of PTO" share five of six words, so ROUGE-L is 0.83 even though one is wrong.
Policy answers turn on exactly that kind of small difference.

**The harness is tested before it is trusted.**
Feeding it the reference answers must score near 100%, and feeding it empty answers must score near 0%.

## 4. Run and analyze

Every failed query gets one root cause, because the cause decides the fix.

| Root cause | Meaning | Where the fix goes |
| --- | --- | --- |
| Wrong section found | The needed section was not retrieved | Search, chunking, re-ranking |
| Outdated source | A superseded version was used | Version filter |
| Misread evidence | The right section was there and was misused | Prompt or model |
| Incomplete answer | Required facts are missing | Prompt, number of sections sent |
| Unsupported claim | Nothing cited supports it | Citation rule, prompt |
| Wrong outcome | Answered when it should decline, or the reverse | Guardrails |
| Access control | Restricted text reached the model | Permission filter |
| Judge error | The answer was right and the judge was wrong | Judge rubric |

Changes are made one at a time.
Results are compared query by query, with a confidence interval, and versions that did not help stay in the record.
Service errors are listed separately and never averaged in as wrong answers.
An answer that the model broke, refused or cut short is the model's fault and counts as a failure.

## 5. Continuous evaluation

- Every pull request that touches the prompt, search or corpus runs the dev split and is blocked on a failed gate.
- Publishing a document reruns the queries that depend on it.
- 5% of live answers are checked for groundedness.
- Thumbs-down answers go to human review, and confirmed failures become new test queries.
