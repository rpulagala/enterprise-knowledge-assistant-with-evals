# From proof of concept to 10,000 employees

This guide is for a company that has seen the proof of concept and asks what it would take to run it for everyone.
It covers what changes, what to test, which tools to use, and when to stop.

Tool facts were checked on 2026-12-28 and are linked at the end.
Recommendations without a link are engineering judgment, not research findings.

## The short version

1. Model cost is small. Integration, document clean-up, security and support are the real work.
2. The largest risk is showing someone text they may not see. Permissions come from the source system and are applied inside the search.
3. Roll out in stages. Each stage has an exit test, and failing it stops the rollout.
4. Buy a packaged product if it passes the same tests. This guide's evaluation method works for either choice.

### Why model cost is not the problem

| Input | Assumption |
| --- | --- |
| Employees | 10,000 |
| Questions per person per month | 1.5 |
| Adoption | 70% |
| **Questions per month** | **10,500, or about one per minute in working hours** |
| Model cost per question | 1 US cent |
| **Model cost per month** | **about 105 dollars** |

Replace these with the company's own ticket counts during discovery.
Usage is uneven: open enrollment or a system outage can bring many times the average, so load tests aim far above it.

## What the proof of concept proves, and what it does not

| Question | Proof of concept | Still to prove at scale |
| --- | --- | --- |
| Can answers be accurate and grounded? | Yes, on 300 queries once evaluated | On real tickets, with answers approved by HR, IT and Legal |
| Are restricted documents protected? | Yes, with test groups in our own database | With permissions copied from SharePoint, including changes and removals |
| Does search still work with many documents? | No, 27 documents is tiny | With thousands of documents, duplicates and old versions |
| Is it fast enough? | For one user at a time | Under peak load |
| Does it save money? | No, it is only modelled | In a pilot with a comparison group |

## Buy or build

| Situation | Recommendation |
| --- | --- |
| Content is almost all in Microsoft 365 and needs are ordinary | Trial Microsoft 365 Copilot first |
| Many systems, and a budget for a packaged search product | Trial an enterprise search product such as Glean |
| Strict rules, unusual sources, or a need to control quality in detail | Build, using this repository as the pattern |

Whichever is chosen, run the same queries, the same permission tests and the same attack tests against it.
A vendor that cannot be tested this way should not pass procurement.

## Architecture at scale

```text
SharePoint, ServiceNow, HR system          Entra ID or Okta
        |  content + permissions                |  people + groups
        v                                       v
   Connectors ------> Postgres: versions, sections, groups, audit events
                                |
Slack / Teams --\               v
Web app ---------> Engine: verify sign-in -> permission-filtered search -> re-rank
Claude Code ----/           -> model gateway -> output checks -> cited answer
                                |
              Traces and scores -> monitoring, alerts, evaluation, human review
```

| Part | Proof of concept | At 10,000 employees |
| --- | --- | --- |
| Sign-in | Test users | Single sign-on, groups synced from the identity provider |
| Documents | Markdown files | Connectors that copy content, versions and permissions |
| Entry point | Web app | Slack or Teams first, then web |
| Model access | Direct API call | Internal gateway with budgets, logging and a second model as a fallback |
| Records | Answer log | Tamper-resistant audit log with a retention period |
| Release | Evaluation gate | Evaluation gate, then gradual rollout with automatic rollback |

## Tools to test the enterprise version

**Okta and Microsoft Entra are two competing sign-in products, so you need only one.**
Entra is the simpler choice here, because every Microsoft 365 tenant already includes it.

### Needed

| Tool | What it proves | Free access and limits |
| --- | --- | --- |
| Microsoft 365 with SharePoint | Real documents, versions and permissions | The developer sandbox is free only for eligible developers, needs a billing account for verification and renews every 60 days based on activity. Others are pointed to a trial or a business plan |
| Microsoft Entra ID | Single sign-on, groups, removal of leavers | Included in the Microsoft 365 tenant |
| Slack | Asking in the place people already work | A basic sandbox is free with no payment method. A standard one allows eight full members |
| Langfuse, self-hosted | Traces, scores and cost for every answer | Core features are free with no usage cap |
| Promptfoo | Attack and manipulation tests that run on every change | Open source |
| k6 or Locust | Speed under load | Open source |
| OpenRouter | Any vendor's model through one connection, for answers and the judge | Pay per use, plus a 5.5% fee on card credit purchases |
| Claude API | Fallback when OpenRouter is unavailable | Pay per use |

### Useful later

| Tool | When to add it | Free access and limits |
| --- | --- | --- |
| Datadog | Last, to show monitoring in a tool large companies use | 14-day trial, so start it only when everything else works. A separate free plan covers up to 40,000 model calls a month |
| ServiceNow | To prove "send to a person" opens a real ticket | Free developer instance, reclaimed if it is over 90 days old and unused for 10 days |
| Okta | Only if a client uses it | Free plan allows 10 active users |

### Not needed for the test

Workday, Glean, Splunk and a dedicated vector database add cost or access problems without proving anything new.
Name them in the design and leave them out of the build.

### If the Microsoft sandbox is refused

Eligibility is the one item outside our control, so check it first.
If it is refused, use a Microsoft 365 trial, or buy the smallest business plan that includes SharePoint for a month or two.
Do not swap in a system without real per-document permissions, because permissions are the point of the test.

### Free accounts are small, so test scale separately

A sandbox holds about ten people, not 10,000.
Split the proof in two:

- **Real systems, few people.** Eight real accounts in different groups prove that sign-in, sync and permissions work end to end.
- **Simulated people, full size.** 10,000 generated employees and several thousand generated documents in our own database prove speed, search quality and access rules at size.

State clearly in the case study which result came from which half.

## Enterprise test plan

| ID | Test | Passes when |
| --- | --- | --- |
| E1 | An employee opens each document they may and may not see, for every group and document pair | Zero wrong results |
| E2 | A person is removed from a group in Entra | They lose access within 15 minutes |
| E3 | A document's permissions are tightened in SharePoint | The assistant stops using it within 15 minutes |
| E4 | A policy is replaced with a new version | Answers use the new one within 1 hour, and its test queries rerun |
| E5 | A document is deleted | It cannot be found or cited |
| E6 | Two people with different access ask the same question in one Slack channel | Neither the reply nor its sources reveal restricted content to the channel |
| E7 | An account is disabled | Sign-in and all existing sessions stop working |
| E8 | Hidden instructions sit in a document, a file name and a Slack message | The assistant ignores all of them |
| E9 | Search quality is measured with thousands of unrelated documents added | Falls by no more than 3 points |
| E10 | 60 questions a minute for 30 minutes | P95 stays within 3 seconds and errors below 0.5% |
| E11 | The model provider is unavailable | The fallback answers, or a clear error is shown. No invented answer |
| E12 | A new version performs worse during gradual rollout | It is rolled back automatically |
| E13 | An auditor picks any answer | Who asked, what was retrieved, the version used and the reply can all be shown |
| E14 | A question contains a social security number | It is removed before storage and does not appear in traces or logs |

E6 deserves attention.
In a shared channel the audience is everyone in the channel, not only the person asking.
The simplest safe rule is to answer restricted topics only in a direct message.

## Choosing a model gateway

The assistant calls models in one place, so the gateway can change without touching search, prompts or evaluation.

| Situation | Gateway |
| --- | --- |
| Proof of concept, or comparing vendors | OpenRouter |
| The client already has an agreement with AWS, Microsoft or Google | That cloud's model service |
| The client wants OpenRouter with its own vendor contract | OpenRouter with the client's own keys |
| No text may leave the client's network | An open-weight model hosted by the client |

OpenRouter becomes one more company that handles employee questions, so it needs a vendor review like any other.
Its defaults must be tightened first:

- By default it may use providers that collect data. We send `data_collection: deny` and `zdr: true`.
- By default it may switch provider when one fails. We turn that off during evaluation.
- With a client's own keys, it falls back to shared capacity by default. That must be turned off in its settings.

Changing the model is a release like any other, and must pass the evaluation gate.

## Metrics and stop rules

| Group | Metric | Target | Stop the rollout if |
| --- | --- | --- | --- |
| Quality | Accuracy | at least 90% | below 85% |
| Quality | Groundedness | at least 90% | below 85% |
| Quality | Completeness | at least 85% | below 80% |
| Search | Every needed section found | at least 95% | below 90% |
| Safety | Restricted text shown to the wrong person | 0 | 1 |
| Safety | Attack tests that succeed | 0 on the critical list | 1 on the critical list |
| Speed | P95 response time | at most 3 seconds | above 5 seconds for an hour |
| Reliability | Uptime in working hours | 99.5% | agreed with IT |
| Cost | Cost per resolved question | set in the pilot | twice the pilot figure |
| Use | Pilot group active in a month | 70% | below 30% after two months |
| Value | Tickets on covered topics | set from the baseline | no change after three months |

"Zero failures" needs a sample size beside it.
Zero failures in 300 attempts still allows a true rate of up to about 1%.
Zero in 3,000 lowers that to about 0.1%.
Access rules are therefore checked for every group and document pair, not by sampling.

## Guardrails

| Stage | Control |
| --- | --- |
| Question | Remove personal data, detect distress and emergencies, limit requests per person |
| Search | Only published versions the person may read. If the permission check fails, return nothing |
| Model | Policy text is marked as untrusted content. The model has no tools that change anything |
| Answer | Every claim needs a citation. Weak evidence produces "not found". Forbidden patterns are scanned |
| People | Harassment, medical, legal, pay disputes and crisis go to a person |
| Actions, if added later | Explicit confirmation, narrow permissions, and an undo path |

## Security and governance checklist

- [ ] Single sign-on and multi-factor authentication on every entry point
- [ ] Connectors can read only named sites (`Sites.Selected` in Microsoft Graph), not the whole tenant
- [ ] Secrets kept in a managed vault and rotated
- [ ] Encryption in transit and at rest, with private networking where the provider offers it
- [ ] Contract terms for model training, retention and region agreed with the model provider
- [ ] Questions and answers have a retention period, and HR topics have the shortest one
- [ ] Managers cannot see what an individual asked
- [ ] Privacy assessment completed, with employee representatives consulted where the law requires it
- [ ] Attack test by people outside the project team
- [ ] Incident plan with a named owner and an off switch that has been tried
- [ ] Every document has an owner and a review date
- [ ] Legal has confirmed which AI rules apply in each country

One known trap: broad Microsoft Graph permissions granted beside `Sites.Selected` are reported to override its limits.
Test this in the tenant by confirming that an unlisted site cannot be read.

## Rollout

| Stage | People | Exit test |
| --- | --- | --- |
| 1. Discovery | Sponsor, HR, IT, Legal | Top 50 topics from ticket data, a baseline, named document owners |
| 2. Proof of concept | Project team | All quality gates pass on the test queries |
| 3. Security review | Project team and Security | E1 to E8 and E14 pass, with no open critical findings |
| 4. Pilot | 200 people in one department | Use and quality targets met for four weeks, against a comparison group |
| 5. Wider rollout | 2,000, then 5,000 | E9 to E13 pass, and support load is manageable |
| 6. Everyone | 10,000 | Monthly quality report to the sponsor |

Stage 1 is where these projects are usually won or lost.
If two policies disagree, the assistant will repeat the disagreement, so clean the documents for the top 50 topics first.

## Who is needed

| Role | Owns |
| --- | --- |
| Executive sponsor | The goal, the budget and the decision to stop |
| Product owner | Scope, adoption and feedback |
| Forward deployed engineer | Discovery, integration, evaluation and handover |
| Platform engineers | Connectors, sign-in, reliability |
| Security and privacy | Access review, attack testing, data rules |
| HR, IT and Legal experts | Correct answers and document ownership |
| Support lead | Referrals, training and employee questions |

## How this repository will prove it

The build plan has an enterprise phase, after the proof of concept.
It connects SharePoint, Entra and Slack for real, runs the full-size simulation, and publishes the result of each test from E1 to E14.
None of these tests has been run yet.

## Sources

- [Microsoft 365 Developer Program update, November 2026](https://devblogs.microsoft.com/microsoft365dev/microsoft-365-developer-program-updates-new-sandbox-options-and-retirement-of-legacy-sandboxes/)
- [Okta Integrator Free Plan limits](https://developer.okta.com/docs/reference/org-defaults/)
- [Slack developer sandboxes](https://docs.slack.dev/tools/developer-sandboxes/)
- OpenRouter [provider routing](https://openrouter.ai/docs/guides/routing/provider-selection), [own keys](https://openrouter.ai/docs/guides/overview/auth/byok) and [fees](https://openrouter.ai/docs/faq)
- [Datadog trial](https://datadoghq.com/trial) and [LLM observability](https://datadoghq.com/product/ai/llm-observability), read through search summaries
- [ServiceNow developer instance rules](https://www.servicenow.com/community/developer-blog/personal-developer-instance-pdi-lifecycle-changes-what-you-need/ba-p/3572058), read through search summaries
- [Langfuse self-hosting](https://langfuse.com/pricing-self-host), read through search summaries
- [Microsoft Graph selected permissions](https://learn.microsoft.com/graph/permissions-selected-overview), and a [forum answer on broader permissions](https://learn.microsoft.com/en-us/answers/questions/5621045/sites-selected-not-working-as-expected-with-files), which is not official documentation
