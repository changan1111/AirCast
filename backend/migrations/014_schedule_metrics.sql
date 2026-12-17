-- 1.10.0: scheduled publishing + performance numbers read back from the platforms.
--
-- A scheduled publication is an ordinary publication in state 'queued' whose job has run_after in the future;
-- scheduled_at remembers the time the person chose (shown in the calendar). Nothing new is needed in the state list.
ALTER TABLE publications ADD COLUMN IF NOT EXISTS scheduled_at       timestamptz;
ALTER TABLE publications ADD COLUMN IF NOT EXISTS scheduled_by       bigint REFERENCES users(id);
ALTER TABLE publications ADD COLUMN IF NOT EXISTS metrics_next_at    timestamptz;   -- when the numbers are due to be read again (NULL = done / not applicable)
ALTER TABLE publications ADD COLUMN IF NOT EXISTS metrics_checked_at timestamptz;
ALTER TABLE publications ADD COLUMN IF NOT EXISTS metrics_status     text;          -- ok | partial | not_found | unavailable | no_id
ALTER TABLE publications ADD COLUMN IF NOT EXISTS metrics_detail     text;
CREATE INDEX IF NOT EXISTS publications_scheduled   ON publications(scheduled_at) WHERE scheduled_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS publications_metrics_due ON publications(metrics_next_at) WHERE metrics_next_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS publications_finished    ON publications(finished_at) WHERE state = 'published';

-- One row per reading. Views mean what each platform means by it (YouTube views, Instagram/Facebook plays, X impressions).
CREATE TABLE IF NOT EXISTS publication_metrics (
  id             bigserial PRIMARY KEY,
  publication_id bigint NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
  fetched_at     timestamptz NOT NULL DEFAULT now(),
  age_hours      real,
  views          bigint,
  likes          bigint,
  comments       bigint,
  shares         bigint,
  saves          bigint,
  reach          bigint,
  raw            jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS publication_metrics_pub ON publication_metrics(publication_id, fetched_at DESC);

CREATE OR REPLACE VIEW publication_latest_metrics AS
  SELECT DISTINCT ON (publication_id) * FROM publication_metrics ORDER BY publication_id, fetched_at DESC;

-- Posts that were published before this upgrade get one reading now and then follow the normal schedule.
UPDATE publications SET metrics_next_at = now()
 WHERE state = 'published' AND mode = 'live' AND external_id IS NOT NULL AND metrics_next_at IS NULL
   AND finished_at > now() - interval '30 days';
