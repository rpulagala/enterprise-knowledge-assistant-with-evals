# Data model

This is settled before any screen is built.
A change to cardinality after the screens exist is a rewrite, not a migration.

## The three decisions that matter most

1. **A question can have many answers, and every answer belongs to one assistant config.**
   Regenerated answers, evaluation runs and live traffic all point at the same `assistant_config`.
   That is what lets a live complaint be traced to the exact prompt, model and search settings that caused it.
2. **Citations and evidence point to a section of a specific document version.**
   They never point to a chunk, because chunking is something we experiment with and the evidence must outlive each experiment.
3. **A score row holds one dimension from one scorer.**
   An exact check, the AI judge and two human reviewers can all score the same answer without overwriting each other, which is what makes judge calibration possible.
   Scores belong to the answer, not to the evaluation result, so live answers and evaluation answers are scored and reviewed in the same way.

## Entities

```mermaid
erDiagram
  source ||--o{ document : provides
  source ||--o{ sync_run : "synced by"
  document ||--|{ document_version : "has versions"
  document_version ||--|{ section : contains
  document ||--o{ document_access : "readable through"
  audience_group ||--o{ document_access : grants
  employee ||--o{ group_membership : has
  audience_group ||--o{ group_membership : includes
  employee ||--o{ audit_event : causes
  index_build ||--|{ chunk : produces
  section ||--o{ chunk : "split into"
  index_build ||--o{ assistant_config : "used by"
  employee ||--o{ conversation : starts
  conversation ||--|{ question : contains
  question ||--o{ answer : "answered by"
  assistant_config ||--o{ answer : produces
  answer ||--o{ citation : includes
  section ||--o{ citation : "cited in"
  answer ||--o{ retrieved_section : considered
  section ||--o{ retrieved_section : "ranked in"
  answer ||--o{ feedback : receives
  question ||--o| escalation : "may open"
  dataset_version ||--|{ test_query : contains
  test_query ||--o{ key_fact : requires
  section ||--o{ key_fact : proves
  assistant_config ||--o{ eval_run : "evaluated in"
  dataset_version ||--o{ eval_run : "used by"
  eval_run ||--o{ eval_result : contains
  test_query ||--o{ eval_result : "scored in"
  eval_result ||--o| answer : grades
  answer ||--o{ score : has
  answer ||--o| review_item : "queued as"
  review_item ||--o{ review : "reviewed in"
  employee ||--o{ review : submits
  review ||--o{ score : records
  answer ||--o{ escalation : "attached to"
  content_gap ||--o{ question : groups
  question ||--o{ test_query : "may become"
  document_version ||--o{ eval_run : "may trigger"
  assistant_config ||--o{ assistant_config : "changed from"
  assistant_config ||--o{ config_release : "released as"
  eval_run ||--o{ gate_result : "decided by"
```

## Attributes and timestamps

Every state change that we will want to measure gets its own timestamp.
A status column with `updated_at` says where something is, and can never say how long it took to get there.

| Entity | Key attributes | Timestamps |
| --- | --- | --- |
| source | kind (`files` or `sharepoint`), location | connected_at, disabled_at |
| sync_run | items seen, changed and failed | started_at, completed_at |
| document | code (such as `hr-01`), title, domain, owner, source, external_id | created_at, deleted_at |
| document_version | version, title, trust (`internal` or `third_party`), content_hash, effective_date | uploaded_at, approved_at, published_at, superseded_at |
| section | number, heading, text | none, fixed once published |
| audience_group | name, external_id from the identity provider | created_at |
| document_access | document, group | granted_at, revoked_at |
| group_membership | employee, group | granted_at, revoked_at |
| employee | sign-in subject, country, role | created_at, deactivated_at |
| audit_event | action, target, outcome, reason. Rows are only ever added | occurred_at |
| index_build | chunking settings, embedding model, dimensions | started_at, completed_at |
| chunk | text, embedding, position | none, rebuilt with the index |
| assistant_config | label, parent config, change summary, decision and reason, prompt and prompt_hash, gateway (`openrouter` or `claude`), model, routing settings, effort, search settings, re-ranker, index_build | created_at, decided_at |
| config_release | assistant_config. One row for each period a version was live, so a version can be released again without losing its history | released_at, retired_at |
| conversation | surface (`web`, `mcp` or `eval`) | started_at |
| question | redacted text, country used, content_gap when unanswered | received_at |
| content_gap | topic, owner, drafted request | first_seen_at, drafted_at, sent_at, resolved_at |
| answer | text, outcome, urgent (`emergency`, `distress` or empty), token counts, cost, gateway used, generation_id, model served, provider served, stop reason, error class, output check result | received_at, retrieved_at, reranked_at, first_token_at, completed_at, sampled_at |
| retrieved_section | rank and score at each search stage, sent_to_model | none |
| citation | quoted text, position in the answer | none |
| feedback | rating, reason, note | created_at, updated_at |
| escalation | question, answer whose sources are attached (optional), team, resolution | opened_at, acknowledged_at, resolved_at |
| dataset_version | label, content_hash | created_at, frozen_at |
| test_query | code, domain, question, source sections, text that must not appear, expected outcome, difficulty, persona, tags, split, reference answer, origin, source question when it came from live use | verified_at, verified_by |
| key_fact | quote | none |
| eval_run | split or list of queries, trigger (`manual`, `pull_request` or `document_published`), document_version that triggered it, repetitions, judge model and prompt hash, git commit, cost ceiling, stop reason, release reason for the test split, decision (`pass`, `blocked` or `incomplete`) | started_at, completed_at, decided_at |
| eval_result | repetition, status (`scored`, `truncated` or `error`), root cause | completed_at |
| score | dimension, scorer type (`check`, `judge` or `human`), scorer, value, explanation, details (missing facts and unsupported claims by name), review when human | assigned_at, scored_at |
| gate_result | dimension, target, observed, passed | decided_at |
| review_item | answer, reason (`safety`, `disagreement`, `random`, `calibration` or `thumbs_down`), critical | queued_at, settled_at |
| review | reviewer, role (`first`, `second` or `adjudicator`), note | assigned_at, submitted_at |
| alert | metric, target, observed | breached_at, opened_at, resolved_at |

## Rules the database enforces

- One published version per document at a time, through a partial unique index on `document_version`.
- One document per `(source, external_id)`, so a repeated sync never creates duplicates.
- One active grant per `(document, group)` and per `(employee, group)`.
- One result per `(eval_run, test_query, repetition)`.
- One score per `(answer, dimension, scorer type, scorer)`. The scorer of a judge score names its model and prompt hash, so a revised judge adds rows and overwrites nothing.
- One review item per answer, and one review per `(review_item, employee)`.
- One open `config_release` at a time.
- A superseded document version can never become current again. Going back means publishing a new version.
- A human score belongs to a review of the same answer.
- A citation points to a section that was sent to the model for that answer.
- Timestamps within one row are in order.
- One feedback row per `(answer, employee)`, which the employee can change.
- The settings of an `assistant_config` and a frozen `dataset_version` are never updated. A change creates a new row. Only the decision fields are filled in later.
- `answer.error_class` is set when the service failed, and those rows are left out of quality averages.

## Rules the search query enforces

Permission and version filters are part of the search query itself:

- only the published version of a document
- only documents that are not deleted
- only documents that share an active group with the signed-in employee

Access belongs to the document, not to one version of it.
Removing access in SharePoint must hide every version at once.
Because grants and removals are timestamped, the delay between a removal in the source system and its effect here can be measured.

Filtering after the search is not enough.
Restricted text would already have reached the application, and it would have used up places in the top results.

## Who may see text that people write

Questions, notes, drafts and answers can repeat something from a restricted document.
Looking for restricted words or figures in them does not work, because a figure can be written in many ways, and hiding a correct guess confirms it.
The rule is therefore about access and never about content:

- People can always read what they wrote themselves.
- Other people's text is hidden whole when its author could read a document at the time that the reader's groups could not read then and cannot read now.
  Restricting a document later therefore does not hide older text, because its readers could already see that document.
- An answer is hidden whole from anyone who may not read every section that was sent to the model for it, and the question it answers follows the first rule.
- Text made from other text, such as a drafted request or a new test query, keeps the strictest limit of what it was made from.
- When the author or source is not known, the text is hidden.
- The notice that something is hidden says why, and is the same whatever the text holds.

## Files and the database

The files in `corpus/` fill an empty database.
After that the database is the record: loading again adds documents that are missing, and never changes the access, versions or state of a document that people have changed in the app.

## What the repository holds today

The Markdown files in `corpus/` and `evals/dataset/queries.jsonl` are the seed for `source`, `document`, `document_version`, `document_access`, `section`, `test_query` and `key_fact`.
Phase 1 loads them into Postgres without changing their shape.
