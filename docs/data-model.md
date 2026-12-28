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
  eval_result ||--o{ score : has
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
| document_version | version, trust (`internal` or `third_party`), content_hash, effective_date | uploaded_at, approved_at, published_at, superseded_at |
| section | number, heading, text | none, fixed once published |
| audience_group | name, external_id from the identity provider | created_at |
| document_access | document, group | granted_at, revoked_at |
| group_membership | employee, group | granted_at, revoked_at |
| employee | sign-in subject, country, role | created_at, deactivated_at |
| audit_event | action, target, outcome, reason. Rows are only ever added | occurred_at |
| index_build | chunking settings, embedding model | started_at, completed_at |
| chunk | text, embedding, position | none, rebuilt with the index |
| assistant_config | label, prompt and prompt_hash, gateway (`openrouter` or `claude`), model, routing settings, effort, search settings, re-ranker, index_build | created_at, released_at, retired_at |
| conversation | surface (`web`, `mcp` or `eval`) | started_at |
| question | redacted text, country used | received_at |
| answer | text, outcome, token counts, cost, gateway used, generation_id, model served, provider served, stop reason, error class | received_at, retrieved_at, reranked_at, first_token_at, completed_at |
| retrieved_section | rank and score at each search stage, sent_to_model | none |
| citation | quoted text, position in the answer | none |
| feedback | rating, reason, note | created_at |
| escalation | team, resolution | opened_at, acknowledged_at, resolved_at |
| dataset_version | label, content_hash | created_at, frozen_at |
| test_query | code, question, expected outcome, difficulty, persona, tags, split, reference answer, origin | verified_at, verified_by |
| key_fact | quote | none |
| eval_run | split, repetitions, judge model and prompt hash, git commit | started_at, completed_at |
| eval_result | repetition, status (`scored`, `truncated` or `error`), root cause | completed_at |
| score | dimension, scorer type (`check`, `judge` or `human`), scorer, value, explanation | assigned_at, scored_at |
| gate_result | dimension, target, observed, passed | decided_at |

## Rules the database enforces

- One published version per document at a time, through a partial unique index on `document_version`.
- One document per `(source, external_id)`, so a repeated sync never creates duplicates.
- One active grant per `(document, group)` and per `(employee, group)`.
- One result per `(eval_run, test_query, repetition)`.
- One score per `(eval_result, dimension, scorer type, scorer)`.
- One feedback row per `(answer, employee)`, which the employee can change.
- `assistant_config` and a frozen `dataset_version` are never updated. A change creates a new row.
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

## What the repository holds today

The Markdown files in `corpus/` and `evals/dataset/queries.jsonl` are the seed for `source`, `document`, `document_version`, `document_access`, `section`, `test_query` and `key_fact`.
Phase 1 loads them into Postgres without changing their shape.
