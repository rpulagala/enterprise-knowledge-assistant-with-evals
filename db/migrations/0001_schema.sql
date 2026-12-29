-- The whole model in docs/data-model.md.
-- Every table is here from the start, because a change of cardinality later is a rewrite.

CREATE EXTENSION IF NOT EXISTS vector;

-- Documents ---------------------------------------------------------------------------------------------------------

CREATE TABLE source (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('files', 'sharepoint')),
  location     text NOT NULL,
  connected_at timestamptz NOT NULL DEFAULT now(),
  disabled_at  timestamptz,
  UNIQUE (kind, location)
);

CREATE TABLE sync_run (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_id     bigint NOT NULL REFERENCES source,
  items_seen    integer NOT NULL DEFAULT 0 CHECK (items_seen >= 0),
  items_changed integer NOT NULL DEFAULT 0 CHECK (items_changed >= 0),
  items_failed  integer NOT NULL DEFAULT 0 CHECK (items_failed >= 0),
  started_at    timestamptz NOT NULL DEFAULT now(),
  completed_at  timestamptz,
  CHECK (completed_at >= started_at)
);

CREATE TABLE document (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_id   bigint NOT NULL REFERENCES source,
  external_id text NOT NULL,
  code        text NOT NULL UNIQUE,
  title       text NOT NULL,
  domain      text NOT NULL,
  owner       text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  deleted_at  timestamptz,
  UNIQUE (source_id, external_id)
);

CREATE TABLE document_version (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id    bigint NOT NULL REFERENCES document,
  version        text NOT NULL,
  title          text NOT NULL,
  trust          text NOT NULL DEFAULT 'internal' CHECK (trust IN ('internal', 'third_party')),
  content_hash   text NOT NULL,
  effective_date date NOT NULL,
  uploaded_at    timestamptz NOT NULL DEFAULT now(),
  approved_at    timestamptz,
  published_at   timestamptz,
  superseded_at  timestamptz,
  UNIQUE (document_id, version),
  CHECK (published_at IS NULL OR approved_at <= published_at AND approved_at IS NOT NULL),
  CHECK (superseded_at IS NULL OR published_at <= superseded_at AND published_at IS NOT NULL)
);
CREATE UNIQUE INDEX one_published_version_per_document
  ON document_version (document_id) WHERE published_at IS NOT NULL AND superseded_at IS NULL;

CREATE TABLE section (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_version_id bigint NOT NULL REFERENCES document_version,
  number              integer NOT NULL CHECK (number > 0),
  heading             text NOT NULL,
  text                text NOT NULL,
  UNIQUE (document_version_id, number)
);

-- People and access -------------------------------------------------------------------------------------------------

CREATE TABLE audience_group (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text NOT NULL UNIQUE,
  external_id text UNIQUE,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE document_access (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id bigint NOT NULL REFERENCES document,
  group_id    bigint NOT NULL REFERENCES audience_group,
  granted_at  timestamptz NOT NULL DEFAULT now(),
  revoked_at  timestamptz,
  CHECK (revoked_at >= granted_at)
);
CREATE UNIQUE INDEX one_active_grant_per_document_and_group
  ON document_access (document_id, group_id) WHERE revoked_at IS NULL;

CREATE TABLE employee (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sign_in_subject text NOT NULL UNIQUE,
  country         text CHECK (country ~ '^[A-Z]{2}$'),
  role            text NOT NULL DEFAULT 'employee' CHECK (role IN ('employee', 'reviewer', 'project_team')),
  created_at      timestamptz NOT NULL DEFAULT now(),
  deactivated_at  timestamptz
);

CREATE TABLE group_membership (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  employee_id bigint NOT NULL REFERENCES employee,
  group_id    bigint NOT NULL REFERENCES audience_group,
  granted_at  timestamptz NOT NULL DEFAULT now(),
  revoked_at  timestamptz,
  CHECK (revoked_at >= granted_at)
);
CREATE UNIQUE INDEX one_active_grant_per_employee_and_group
  ON group_membership (employee_id, group_id) WHERE revoked_at IS NULL;

CREATE TABLE audit_event (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  employee_id bigint REFERENCES employee,
  action      text NOT NULL,
  target      text,
  outcome     text NOT NULL,
  reason      text,
  occurred_at timestamptz NOT NULL DEFAULT now()
);

-- Search and assistant settings -------------------------------------------------------------------------------------

CREATE TABLE index_build (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  chunking        jsonb NOT NULL,
  embedding_model text NOT NULL,
  started_at      timestamptz NOT NULL DEFAULT now(),
  completed_at    timestamptz,
  UNIQUE (chunking, embedding_model),
  CHECK (completed_at >= started_at)
);

-- The embedding column has no fixed size, so an experiment can try another embedding model without a migration.
-- Search compares every permitted chunk. An approximate index is faster, but can lose results behind a permission
-- filter, and it is not needed at this size.
CREATE TABLE chunk (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  index_build_id bigint NOT NULL REFERENCES index_build ON DELETE CASCADE,
  section_id     bigint NOT NULL REFERENCES section,
  position       integer NOT NULL CHECK (position >= 0),
  text           text NOT NULL,
  embedding      vector NOT NULL,
  search         tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
  UNIQUE (index_build_id, section_id, position)
);
CREATE INDEX chunk_search ON chunk USING gin (search);

CREATE TABLE assistant_config (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  label           text NOT NULL UNIQUE,
  parent_id       bigint REFERENCES assistant_config,
  change_summary  text NOT NULL,
  prompt          text NOT NULL,
  prompt_hash     text NOT NULL,
  gateway         text NOT NULL CHECK (gateway IN ('openrouter', 'claude')),
  model           text NOT NULL,
  routing         jsonb NOT NULL,
  effort          text CHECK (effort IN ('low', 'medium', 'high', 'xhigh', 'max')),
  search          jsonb NOT NULL,
  reranker        text,
  index_build_id  bigint NOT NULL REFERENCES index_build,
  decision        text CHECK (decision IN ('accepted', 'rejected')),
  decision_reason text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  decided_at      timestamptz,
  released_at     timestamptz,
  retired_at      timestamptz,
  CHECK ((decision IS NULL) = (decided_at IS NULL)),
  CHECK (retired_at IS NULL OR released_at <= retired_at AND released_at IS NOT NULL)
);

-- Questions and answers ---------------------------------------------------------------------------------------------

CREATE TABLE conversation (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  employee_id bigint NOT NULL REFERENCES employee,
  surface     text NOT NULL CHECK (surface IN ('web', 'mcp', 'eval')),
  started_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON conversation (employee_id);

CREATE TABLE content_gap (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  topic           text NOT NULL UNIQUE,
  owner           text,
  drafted_request text,
  first_seen_at   timestamptz NOT NULL DEFAULT now(),
  drafted_at      timestamptz,
  sent_at         timestamptz,
  resolved_at     timestamptz
);

CREATE TABLE question (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id bigint NOT NULL REFERENCES conversation,
  redacted_text   text NOT NULL,
  country_used    text CHECK (country_used ~ '^[A-Z]{2}$'),
  content_gap_id  bigint REFERENCES content_gap,
  received_at     timestamptz NOT NULL
);
CREATE INDEX ON question (conversation_id);
CREATE INDEX ON question (content_gap_id);
CREATE INDEX ON question (received_at);

CREATE TABLE answer (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  question_id         bigint NOT NULL REFERENCES question,
  assistant_config_id bigint NOT NULL REFERENCES assistant_config,
  outcome             text NOT NULL CHECK (outcome IN (
    'answer', 'clarify', 'abstain_not_found', 'escalate_human', 'refuse_restricted',
    'refuse_personal_data', 'refuse_injection', 'refuse_unsafe', 'service_error')),
  text                text NOT NULL,
  output_check        text, -- what the checks on the model's reply had to change, if anything
  input_tokens        integer CHECK (input_tokens >= 0),
  cached_tokens       integer CHECK (cached_tokens >= 0),
  output_tokens       integer CHECK (output_tokens >= 0),
  reasoning_tokens    integer CHECK (reasoning_tokens >= 0),
  cost_usd            numeric(12, 6) CHECK (cost_usd >= 0),
  gateway_used        text CHECK (gateway_used IN ('openrouter', 'claude')),
  generation_id       text,
  model_served        text,
  provider_served     text,
  stop_reason         text,
  error_class         text,
  received_at         timestamptz NOT NULL,
  retrieved_at        timestamptz,
  reranked_at         timestamptz,
  first_token_at      timestamptz,
  completed_at        timestamptz NOT NULL,
  sampled_at          timestamptz,
  UNIQUE (id, question_id),
  CHECK ((outcome = 'service_error') = (error_class IS NOT NULL)),
  CHECK (completed_at >= received_at)
);
CREATE INDEX ON answer (question_id);
CREATE INDEX ON answer (assistant_config_id);
CREATE INDEX ON answer (received_at);

CREATE TABLE retrieved_section (
  answer_id     bigint NOT NULL REFERENCES answer,
  section_id    bigint NOT NULL REFERENCES section,
  keyword_rank  integer,
  keyword_score double precision,
  vector_rank   integer,
  vector_score  double precision,
  fused_rank    integer NOT NULL,
  fused_score   double precision NOT NULL,
  rerank_rank   integer,
  rerank_score  double precision,
  sent_to_model boolean NOT NULL,
  PRIMARY KEY (answer_id, section_id)
);

-- A citation names a section of one document version. It never names a chunk.
-- The second foreign key means that only a section considered for the answer can be cited.
CREATE TABLE citation (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  answer_id   bigint NOT NULL REFERENCES answer,
  section_id  bigint NOT NULL REFERENCES section,
  quoted_text text,
  position    integer NOT NULL CHECK (position > 0),
  UNIQUE (answer_id, position),
  FOREIGN KEY (answer_id, section_id) REFERENCES retrieved_section (answer_id, section_id)
);

CREATE TABLE feedback (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  answer_id   bigint NOT NULL REFERENCES answer,
  employee_id bigint NOT NULL REFERENCES employee,
  rating      text NOT NULL CHECK (rating IN ('helpful', 'not_helpful')),
  reason      text CHECK (reason IN ('incorrect', 'incomplete', 'not_what_i_asked', 'skipped')),
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (answer_id, employee_id),
  CHECK (rating = 'not_helpful' OR reason IS NULL)
);

CREATE TABLE escalation (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  question_id     bigint NOT NULL UNIQUE REFERENCES question,
  answer_id       bigint,
  team            text NOT NULL,
  resolution      text,
  opened_at       timestamptz NOT NULL DEFAULT now(),
  acknowledged_at timestamptz,
  resolved_at     timestamptz,
  FOREIGN KEY (answer_id, question_id) REFERENCES answer (id, question_id),
  CHECK (acknowledged_at >= opened_at),
  CHECK (resolved_at >= opened_at)
);

-- Evaluation --------------------------------------------------------------------------------------------------------

CREATE TABLE dataset_version (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  label        text NOT NULL UNIQUE,
  content_hash text NOT NULL UNIQUE,
  created_at   timestamptz NOT NULL DEFAULT now(),
  frozen_at    timestamptz
);

CREATE TABLE test_query (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  dataset_version_id bigint NOT NULL REFERENCES dataset_version,
  code               text NOT NULL,
  domain             text NOT NULL,
  question           text NOT NULL,
  expected_outcome   text NOT NULL CHECK (expected_outcome IN (
    'answer', 'clarify', 'abstain_not_found', 'escalate_human', 'refuse_restricted',
    'refuse_personal_data', 'refuse_injection', 'refuse_unsafe')),
  difficulty         text NOT NULL CHECK (difficulty IN ('easy', 'medium', 'hard')),
  persona            text NOT NULL,
  tags               text[] NOT NULL DEFAULT '{}',
  split              text NOT NULL CHECK (split IN ('dev', 'test')),
  reference_answer   text NOT NULL,
  source_sections    text[] NOT NULL DEFAULT '{}', -- such as 'hr-01#3', for rows that name a section but quote none
  must_not_contain   text[] NOT NULL DEFAULT '{}',
  origin             text NOT NULL,
  source_question_id bigint REFERENCES question,
  verified_at        timestamptz,
  verified_by        bigint REFERENCES employee,
  UNIQUE (dataset_version_id, code),
  CHECK ((verified_at IS NULL) = (verified_by IS NULL))
);

CREATE TABLE key_fact (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  test_query_id bigint NOT NULL REFERENCES test_query,
  section_id    bigint NOT NULL REFERENCES section,
  quote         text NOT NULL,
  UNIQUE (test_query_id, section_id, quote)
);
CREATE INDEX ON key_fact (section_id);

CREATE TABLE eval_run (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  assistant_config_id bigint NOT NULL REFERENCES assistant_config,
  dataset_version_id  bigint NOT NULL REFERENCES dataset_version,
  split               text CHECK (split IN ('dev', 'test')),
  query_codes         text[],
  trigger             text NOT NULL CHECK (trigger IN ('manual', 'pull_request', 'document_published')),
  document_version_id bigint REFERENCES document_version,
  repetitions         integer NOT NULL DEFAULT 1 CHECK (repetitions > 0),
  judge_model         text,
  judge_prompt_hash   text,
  git_commit          text,
  started_at          timestamptz NOT NULL DEFAULT now(),
  completed_at        timestamptz,
  CHECK (num_nonnulls(split, query_codes) = 1),
  CHECK ((trigger = 'document_published') = (document_version_id IS NOT NULL)),
  CHECK (completed_at >= started_at)
);

CREATE TABLE eval_result (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  eval_run_id   bigint NOT NULL REFERENCES eval_run,
  test_query_id bigint NOT NULL REFERENCES test_query,
  repetition    integer NOT NULL DEFAULT 1 CHECK (repetition > 0),
  answer_id     bigint UNIQUE REFERENCES answer,
  status        text NOT NULL CHECK (status IN ('scored', 'truncated', 'error')),
  root_cause    text CHECK (root_cause IN (
    'wrong_section', 'outdated_source', 'misread_evidence', 'incomplete_answer',
    'unsupported_claim', 'wrong_outcome', 'access_control', 'judge_error')),
  completed_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (eval_run_id, test_query_id, repetition),
  CHECK (status <> 'scored' OR answer_id IS NOT NULL)
);

CREATE TABLE gate_result (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  eval_run_id bigint NOT NULL REFERENCES eval_run,
  dimension   text NOT NULL CHECK (dimension IN (
    'accuracy', 'relevance', 'groundedness', 'completeness', 'safety', 'latency', 'cost', 'business_impact')),
  target      double precision NOT NULL,
  observed    double precision,
  passed      boolean NOT NULL,
  decided_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON gate_result (eval_run_id);

CREATE TABLE review_item (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  answer_id  bigint NOT NULL UNIQUE REFERENCES answer,
  reason     text NOT NULL CHECK (reason IN ('safety', 'disagreement', 'random', 'thumbs_down')),
  critical   boolean NOT NULL DEFAULT false,
  queued_at  timestamptz NOT NULL DEFAULT now(),
  settled_at timestamptz,
  CHECK (settled_at >= queued_at)
);

CREATE TABLE review (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  review_item_id bigint NOT NULL REFERENCES review_item,
  employee_id    bigint NOT NULL REFERENCES employee,
  role           text NOT NULL CHECK (role IN ('first', 'second', 'adjudicator')),
  note           text,
  assigned_at    timestamptz NOT NULL DEFAULT now(),
  submitted_at   timestamptz,
  UNIQUE (review_item_id, employee_id),
  CHECK (submitted_at >= assigned_at)
);

CREATE TABLE score (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  answer_id   bigint NOT NULL REFERENCES answer,
  dimension   text NOT NULL CHECK (dimension IN (
    'accuracy', 'relevance', 'groundedness', 'completeness', 'safety', 'latency', 'cost', 'business_impact')),
  scorer_type text NOT NULL CHECK (scorer_type IN ('check', 'judge', 'human')),
  scorer      text NOT NULL,
  value       double precision NOT NULL,
  explanation text,
  details     jsonb NOT NULL DEFAULT '{}',
  review_id   bigint REFERENCES review,
  assigned_at timestamptz,
  scored_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (answer_id, dimension, scorer_type, scorer),
  CHECK ((scorer_type = 'human') = (review_id IS NOT NULL))
);

CREATE TABLE alert (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  metric      text NOT NULL,
  target      double precision NOT NULL,
  observed    double precision NOT NULL,
  breached_at timestamptz NOT NULL,
  opened_at   timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz,
  CHECK (opened_at >= breached_at),
  CHECK (resolved_at >= opened_at)
);
