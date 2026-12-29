-- Release history, the time of a changed rating, and rules that 0001 and 0002 left to the code.
-- Existing rows are kept. A row that already breaks a rule stops the migration as a whole.

-- Releases ----------------------------------------------------------------------------------------------------------
-- One row for each period a version was live, so that a version can come back without losing its history.

CREATE TABLE config_release (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  assistant_config_id bigint NOT NULL REFERENCES assistant_config,
  released_at         timestamptz NOT NULL DEFAULT now(),
  retired_at          timestamptz,
  CHECK (retired_at >= released_at)
);
CREATE UNIQUE INDEX one_open_release ON config_release ((true)) WHERE retired_at IS NULL;
CREATE INDEX ON config_release (assistant_config_id);

INSERT INTO config_release (assistant_config_id, released_at, retired_at)
  SELECT id, released_at, retired_at FROM assistant_config WHERE released_at IS NOT NULL ORDER BY released_at, id;

CREATE OR REPLACE FUNCTION keep_config_settings() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  later text[] := ARRAY['decision', 'decision_reason', 'decided_at'];
BEGIN
  IF TG_OP = 'DELETE' OR to_jsonb(NEW) - later IS DISTINCT FROM to_jsonb(OLD) - later THEN
    RAISE EXCEPTION 'assistant_config settings are never changed, create a new row' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
ALTER TABLE assistant_config DROP COLUMN released_at, DROP COLUMN retired_at;

CREATE FUNCTION keep_release() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' OR OLD.retired_at IS NOT NULL
     OR to_jsonb(NEW) - 'retired_at' IS DISTINCT FROM to_jsonb(OLD) - 'retired_at' THEN
    RAISE EXCEPTION 'a config_release is only ever retired, once. Add a new row to release a version again'
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER release_history_is_kept BEFORE UPDATE OR DELETE ON config_release
  FOR EACH ROW EXECUTE FUNCTION keep_release();
GRANT SELECT ON config_release TO knowledge_ask;

-- Feedback ----------------------------------------------------------------------------------------------------------
-- created_at stays the time of the first rating. Before this migration a changed rating overwrote it.

ALTER TABLE feedback ADD COLUMN updated_at timestamptz;
UPDATE feedback SET updated_at = created_at;
ALTER TABLE feedback ALTER COLUMN updated_at SET DEFAULT now(), ALTER COLUMN updated_at SET NOT NULL,
  ADD CHECK (updated_at >= created_at);
REVOKE UPDATE ON feedback FROM knowledge_ask;
GRANT UPDATE (rating, reason, note, updated_at) ON feedback TO knowledge_ask;

-- A case opened without an answer can receive one later.
GRANT UPDATE (answer_id, team) ON escalation TO knowledge_ask;

-- Superseded is final -----------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION keep_published_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  later text[] := ARRAY['superseded_at'];
BEGIN
  IF OLD.published_at IS NOT NULL AND (TG_OP = 'DELETE' OR to_jsonb(NEW) - later IS DISTINCT FROM to_jsonb(OLD) - later) THEN
    RAISE EXCEPTION 'a published document_version is never changed, upload a new version' USING ERRCODE = 'restrict_violation';
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.superseded_at IS NOT NULL AND NEW.superseded_at IS DISTINCT FROM OLD.superseded_at THEN
    RAISE EXCEPTION 'a superseded document_version never becomes current again, publish a new version'
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;

-- A citation points to a section that was sent to the model ---------------------------------------------------------
-- The column is always true and nobody can write it, so the foreign key accepts only a section that was sent.

ALTER TABLE retrieved_section ADD UNIQUE (answer_id, section_id, sent_to_model);
ALTER TABLE citation ADD COLUMN sent_to_model boolean GENERATED ALWAYS AS (true) STORED;
ALTER TABLE citation
  ADD CONSTRAINT citation_was_sent_to_the_model FOREIGN KEY (answer_id, section_id, sent_to_model)
    REFERENCES retrieved_section (answer_id, section_id, sent_to_model),
  DROP CONSTRAINT citation_answer_id_section_id_fkey;

-- A human score belongs to a review of the same answer --------------------------------------------------------------

CREATE FUNCTION score_matches_its_review() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.review_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM review r JOIN review_item i ON i.id = r.review_item_id WHERE r.id = NEW.review_id AND i.answer_id = NEW.answer_id
  ) THEN
    RAISE EXCEPTION 'a human score must belong to a review of the same answer' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM score s JOIN review r ON r.id = s.review_id JOIN review_item i ON i.id = r.review_item_id
             WHERE i.answer_id <> s.answer_id) THEN
    RAISE EXCEPTION 'a stored human score belongs to a review of another answer';
  END IF;
END $$;
CREATE TRIGGER human_score_matches_its_review BEFORE INSERT OR UPDATE ON score
  FOR EACH ROW EXECUTE FUNCTION score_matches_its_review();

-- The two links that the rule above follows never move.
CREATE FUNCTION keep_link() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF to_jsonb(NEW) -> TG_ARGV[0] IS DISTINCT FROM to_jsonb(OLD) -> TG_ARGV[0] THEN
    RAISE EXCEPTION '%.% is never changed', TG_TABLE_NAME, TG_ARGV[0] USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER review_item_keeps_its_answer BEFORE UPDATE ON review_item FOR EACH ROW EXECUTE FUNCTION keep_link('answer_id');
CREATE TRIGGER review_keeps_its_item BEFORE UPDATE ON review FOR EACH ROW EXECUTE FUNCTION keep_link('review_item_id');

-- The size of a vector ----------------------------------------------------------------------------------------------
-- Each index build states the size of its model's vectors, and every chunk of the build must have it. Another build may
-- use a model with another size.

ALTER TABLE index_build ADD COLUMN dimensions integer CHECK (dimensions > 0);
UPDATE index_build b SET dimensions = coalesce((SELECT max(vector_dims(c.embedding)) FROM chunk c WHERE c.index_build_id = b.id), 384);
ALTER TABLE index_build ALTER COLUMN dimensions SET NOT NULL, ADD UNIQUE (id, dimensions);
ALTER TABLE chunk ADD COLUMN dimensions integer GENERATED ALWAYS AS (vector_dims(embedding)) STORED;
ALTER TABLE chunk ADD CONSTRAINT chunk_has_the_vector_size_of_its_build
  FOREIGN KEY (index_build_id, dimensions) REFERENCES index_build (id, dimensions);

-- Rows that are fixed cannot be emptied either ----------------------------------------------------------------------

CREATE TRIGGER assistant_config_is_never_emptied BEFORE TRUNCATE ON assistant_config
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('settings are kept');
CREATE TRIGGER config_release_is_never_emptied BEFORE TRUNCATE ON config_release
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('the history is kept');
CREATE TRIGGER document_version_is_never_emptied BEFORE TRUNCATE ON document_version
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('published versions are kept');
CREATE TRIGGER section_is_never_emptied BEFORE TRUNCATE ON section
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('published sections are kept');
CREATE TRIGGER dataset_version_is_never_emptied BEFORE TRUNCATE ON dataset_version
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('frozen datasets are kept');
CREATE TRIGGER test_query_is_never_emptied BEFORE TRUNCATE ON test_query
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('frozen queries are kept');
CREATE TRIGGER key_fact_is_never_emptied BEFORE TRUNCATE ON key_fact
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('frozen facts are kept');

-- Timestamps within one row are in order ----------------------------------------------------------------------------
-- A comparison with a missing time is unknown, which a CHECK accepts.

ALTER TABLE source ADD CONSTRAINT source_times_in_order CHECK (disabled_at >= connected_at);
ALTER TABLE document ADD CONSTRAINT document_times_in_order CHECK (deleted_at >= created_at);
ALTER TABLE document_version ADD CONSTRAINT document_version_times_in_order CHECK (approved_at >= uploaded_at);
ALTER TABLE employee ADD CONSTRAINT employee_times_in_order CHECK (deactivated_at >= created_at);
ALTER TABLE assistant_config ADD CONSTRAINT assistant_config_times_in_order CHECK (decided_at >= created_at);
ALTER TABLE dataset_version ADD CONSTRAINT dataset_version_times_in_order CHECK (frozen_at >= created_at);
ALTER TABLE score ADD CONSTRAINT score_times_in_order CHECK (scored_at >= assigned_at);
ALTER TABLE escalation ADD CONSTRAINT escalation_times_in_order CHECK (resolved_at >= acknowledged_at);
ALTER TABLE content_gap ADD CONSTRAINT content_gap_times_in_order CHECK (
  (drafted_at >= first_seen_at) IS NOT FALSE
  AND (sent_at >= coalesce(drafted_at, first_seen_at)) IS NOT FALSE
  AND (resolved_at >= coalesce(sent_at, drafted_at, first_seen_at)) IS NOT FALSE);
ALTER TABLE answer ADD CONSTRAINT answer_times_in_order CHECK (
  (retrieved_at >= received_at) IS NOT FALSE
  AND (reranked_at >= coalesce(retrieved_at, received_at)) IS NOT FALSE
  AND (first_token_at >= coalesce(reranked_at, retrieved_at, received_at)) IS NOT FALSE
  AND completed_at >= coalesce(first_token_at, reranked_at, retrieved_at, received_at)
  AND (sampled_at >= completed_at) IS NOT FALSE);
