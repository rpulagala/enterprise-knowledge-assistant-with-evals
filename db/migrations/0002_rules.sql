-- Rules that a CHECK or UNIQUE constraint cannot express.

-- Who may read what -------------------------------------------------------------------------------------------------
-- This function is the only definition. Both searches and open_section join it inside their own query, so text that a
-- person may not read never leaves the database. An unknown or deactivated employee gets no rows.
CREATE FUNCTION readable_section(p_employee_id bigint)
RETURNS TABLE (section_id bigint, document_version_id bigint, document_id bigint)
LANGUAGE sql STABLE AS $$
  SELECT s.id, v.id, d.id
  FROM section s
  JOIN document_version v ON v.id = s.document_version_id AND v.published_at IS NOT NULL AND v.superseded_at IS NULL
  JOIN document d ON d.id = v.document_id AND d.deleted_at IS NULL
  WHERE EXISTS (
    SELECT 1
    FROM document_access a
    JOIN group_membership m ON m.group_id = a.group_id AND m.revoked_at IS NULL
    JOIN employee e ON e.id = m.employee_id AND e.deactivated_at IS NULL
    WHERE a.document_id = d.id AND a.revoked_at IS NULL AND e.id = p_employee_id
  )
$$;

-- Rows that are only added, or fixed after a point ------------------------------------------------------------------

CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% rows cannot be changed: %', TG_TABLE_NAME, TG_ARGV[0] USING ERRCODE = 'restrict_violation';
END $$;

CREATE TRIGGER audit_event_is_append_only BEFORE UPDATE OR DELETE ON audit_event
  FOR EACH ROW EXECUTE FUNCTION refuse_change('rows are only ever added');
CREATE TRIGGER audit_event_is_never_emptied BEFORE TRUNCATE ON audit_event
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change('rows are only ever added');

-- Only the decision, release and retirement of a config are filled in later.
CREATE FUNCTION keep_config_settings() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  later text[] := ARRAY['decision', 'decision_reason', 'decided_at', 'released_at', 'retired_at'];
BEGIN
  IF TG_OP = 'DELETE' OR to_jsonb(NEW) - later IS DISTINCT FROM to_jsonb(OLD) - later THEN
    RAISE EXCEPTION 'assistant_config settings are never changed, create a new row' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER assistant_config_settings_are_fixed BEFORE UPDATE OR DELETE ON assistant_config
  FOR EACH ROW EXECUTE FUNCTION keep_config_settings();

-- A published version and its sections are fixed, because citations and evidence point at them.
CREATE FUNCTION keep_published_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  later text[] := ARRAY['superseded_at'];
BEGIN
  IF OLD.published_at IS NOT NULL AND (TG_OP = 'DELETE' OR to_jsonb(NEW) - later IS DISTINCT FROM to_jsonb(OLD) - later) THEN
    RAISE EXCEPTION 'a published document_version is never changed, upload a new version' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER published_version_is_fixed BEFORE UPDATE OR DELETE ON document_version
  FOR EACH ROW EXECUTE FUNCTION keep_published_version();

CREATE FUNCTION keep_published_section() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  versions bigint[] := CASE TG_OP
    WHEN 'INSERT' THEN ARRAY[NEW.document_version_id]
    WHEN 'DELETE' THEN ARRAY[OLD.document_version_id]
    ELSE ARRAY[OLD.document_version_id, NEW.document_version_id] END;
BEGIN
  IF EXISTS (SELECT 1 FROM document_version WHERE id = ANY (versions) AND published_at IS NOT NULL) THEN
    RAISE EXCEPTION 'sections of a published version are never changed' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER published_section_is_fixed BEFORE INSERT OR UPDATE OR DELETE ON section
  FOR EACH ROW EXECUTE FUNCTION keep_published_section();

-- A frozen dataset never changes, apart from recording that a person has checked a row.
CREATE FUNCTION keep_frozen_dataset() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.frozen_at IS NOT NULL THEN
    RAISE EXCEPTION 'a frozen dataset_version is never changed, create a new one' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER frozen_dataset_is_fixed BEFORE UPDATE OR DELETE ON dataset_version
  FOR EACH ROW EXECUTE FUNCTION keep_frozen_dataset();

CREATE FUNCTION keep_frozen_query() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  later text[] := ARRAY['verified_at', 'verified_by'];
  datasets bigint[] := CASE TG_OP
    WHEN 'INSERT' THEN ARRAY[NEW.dataset_version_id]
    WHEN 'DELETE' THEN ARRAY[OLD.dataset_version_id]
    ELSE ARRAY[OLD.dataset_version_id, NEW.dataset_version_id] END;
BEGIN
  IF EXISTS (SELECT 1 FROM dataset_version WHERE id = ANY (datasets) AND frozen_at IS NOT NULL)
     AND (TG_OP <> 'UPDATE' OR to_jsonb(NEW) - later IS DISTINCT FROM to_jsonb(OLD) - later) THEN
    RAISE EXCEPTION 'queries of a frozen dataset_version are never changed' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER frozen_query_is_fixed BEFORE INSERT OR UPDATE OR DELETE ON test_query
  FOR EACH ROW EXECUTE FUNCTION keep_frozen_query();

CREATE FUNCTION keep_frozen_fact() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  queries bigint[] := CASE TG_OP
    WHEN 'INSERT' THEN ARRAY[NEW.test_query_id]
    WHEN 'DELETE' THEN ARRAY[OLD.test_query_id]
    ELSE ARRAY[OLD.test_query_id, NEW.test_query_id] END;
BEGIN
  IF EXISTS (SELECT 1 FROM test_query q JOIN dataset_version d ON d.id = q.dataset_version_id
             WHERE q.id = ANY (queries) AND d.frozen_at IS NOT NULL) THEN
    RAISE EXCEPTION 'key facts of a frozen dataset_version are never changed' USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER frozen_fact_is_fixed BEFORE INSERT OR UPDATE OR DELETE ON key_fact
  FOR EACH ROW EXECUTE FUNCTION keep_frozen_fact();

-- What the ask path may touch ---------------------------------------------------------------------------------------
-- Everything an employee can trigger runs as this role. It has no right to read test queries, key facts, runs or
-- scores, so a reference answer cannot reach an answer even through a mistake in the code.
DO $$ BEGIN
  CREATE ROLE knowledge_ask NOLOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; -- roles belong to the whole cluster
END $$;
DO $$ BEGIN
  EXECUTE format('GRANT knowledge_ask TO %I', current_user);
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO knowledge_ask', current_schema());
END $$;

GRANT SELECT ON document, document_version, section, audience_group, document_access, group_membership, employee,
  index_build, chunk, assistant_config TO knowledge_ask;
GRANT SELECT, INSERT ON conversation, question, answer, retrieved_section, citation, escalation, review_item
  TO knowledge_ask;
GRANT SELECT, INSERT, UPDATE ON feedback TO knowledge_ask;
GRANT INSERT ON audit_event TO knowledge_ask;
