-- Columns for what the code kept in score details and in the audit record because the model had no place for it.
-- Audit rows stay as they are. What they hold about a run is copied into its columns.

-- What the question or the model signaled -----------------------------------------------------------------------------

ALTER TABLE answer ADD COLUMN urgent text CHECK (urgent IN ('emergency', 'distress'));
-- Until now only the fixed notice showed it, and an urgent answer always begins with that.
UPDATE answer SET urgent = CASE
    WHEN text LIKE 'If anyone is in danger, call 911 in the US or 112 in India now.%' THEN 'emergency'
    WHEN text LIKE 'If you or someone else might be harmed, call 911 in the US or 112 in India now.%' THEN 'distress' END
  WHERE text LIKE 'If %';

-- What an evaluation run was allowed to spend, why it stopped and what was decided on it ------------------------------
-- stop_reason is empty for a run that is complete, still going or was killed. completed_at tells the first from the others.
-- decision is the last one made. gate_result and the audit record keep the earlier ones.

ALTER TABLE eval_run
  ADD COLUMN cost_ceiling_usd numeric(12, 6) CHECK (cost_ceiling_usd > 0),
  ADD COLUMN stop_reason text,
  ADD COLUMN release_reason text CHECK (release_reason ~ '\S'),
  ADD COLUMN decision text CHECK (decision IN ('pass', 'blocked', 'incomplete')),
  ADD COLUMN decided_at timestamptz,
  ADD CONSTRAINT eval_run_decision_has_a_time CHECK ((decision IS NULL) = (decided_at IS NULL)),
  ADD CONSTRAINT eval_run_decided_after_start CHECK (decided_at >= started_at);

UPDATE eval_run r SET
  cost_ceiling_usd = (SELECT substring(e.reason FROM '^ceiling \$([0-9]+(?:\.[0-9]+)?)')::numeric FROM audit_event e
    WHERE e.target = 'eval_run:' || r.id AND e.action IN ('eval_run_started', 'eval_run_resumed') ORDER BY e.id DESC LIMIT 1),
  stop_reason = (SELECT CASE e.outcome WHEN 'stopped' THEN e.reason END FROM audit_event e
    WHERE e.target = 'eval_run:' || r.id AND e.action IN ('eval_run_resumed', 'eval_run_ended') ORDER BY e.id DESC LIMIT 1),
  release_reason = (SELECT e.reason FROM audit_event e
    WHERE e.target = 'eval_run:' || r.id AND e.action = 'test_split_used' ORDER BY e.id DESC LIMIT 1);

-- The code also asks for a reason when a chosen list has a test query in it, which a CHECK cannot see.
ALTER TABLE eval_run ADD CONSTRAINT eval_run_test_split_has_a_reason CHECK (split <> 'test' OR release_reason IS NOT NULL);

-- The calibration sample ----------------------------------------------------------------------------------------------
-- The items with this reason are the sample. It is drawn from every answer, so it goes before the other reasons, or a
-- safety query or a disagreement would be missing from it. critical still says that an item needs two reviewers.

ALTER TABLE review_item DROP CONSTRAINT review_item_reason_check;
ALTER TABLE review_item ADD CONSTRAINT review_item_reason_check
  CHECK (reason IN ('safety', 'disagreement', 'random', 'calibration', 'thumbs_down'));
UPDATE review_item SET reason = 'calibration' WHERE answer_id IN (
  SELECT jsonb_array_elements_text(CASE action WHEN 'calibration_sample' THEN reason::jsonb ELSE '[]' END)::bigint FROM audit_event);
