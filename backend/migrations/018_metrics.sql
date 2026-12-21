-- 1.12: Metrics tab. One row per recording for INDEXING (first seen -> accepted) and one row per preview (proxy) run.
-- Deliberately NO foreign key to recordings: the 3-day index window deletes a recording's entry, but its numbers must stay
-- so a week (or a month) of timings can be compared. They are removed after AIRCAST_METRICS_KEEP_DAYS (default 30).

CREATE TABLE IF NOT EXISTS index_metrics (
  id                   bigserial PRIMARY KEY,
  recording_id         bigint NOT NULL,
  generation           integer NOT NULL DEFAULT 1,
  rel_path             text NOT NULL,
  filename             text NOT NULL,
  original_size_bytes  bigint,
  duration_s           double precision,
  n_frames             bigint,
  codec                text,
  width                integer,
  height               integer,
  index_started_at     timestamptz NOT NULL DEFAULT now(),   -- the indexer first saw the file (INDEX START)
  check_started_at     timestamptz,                          -- the file was stable and the ffprobe / tail-decode checks began
  index_ended_at       timestamptz,                          -- the checks finished: accepted or rejected (INDEX END)
  check_took_s         real,                                 -- time spent in the checks themselves (all attempts)
  check_attempts       integer NOT NULL DEFAULT 0,
  status               text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting','indexed','rejected')),
  reason               text,
  backfilled           boolean NOT NULL DEFAULT false,       -- built from older data when this feature was installed: start times are approximate
  UNIQUE (recording_id, generation)
);
CREATE INDEX IF NOT EXISTS index_metrics_started ON index_metrics(index_started_at DESC);

CREATE TABLE IF NOT EXISTS proxy_metrics (
  id                   bigserial PRIMARY KEY,
  job_id               bigint NOT NULL,
  attempt              integer NOT NULL DEFAULT 1,
  recording_id         bigint NOT NULL,
  generation           integer,
  filename             text NOT NULL,
  kind                 text NOT NULL DEFAULT 'full' CHECK (kind IN ('full','window')),   -- full preview, or a one-minute preview window
  window_start_frame   integer,
  window_frames        integer,
  queued_at            timestamptz,                          -- when the job became ready to run: started_at - queued_at = time waiting in the queue
  started_at           timestamptz NOT NULL DEFAULT now(),   -- PROXY START
  ended_at             timestamptz,                          -- PROXY END
  outcome              text NOT NULL DEFAULT 'running' CHECK (outcome IN ('running','succeeded','failed','retry','cancelled','deferred','interrupted','skipped')),
  took_s               real,
  frames               bigint,
  method               text,                                 -- single | parallel xN | live capture
  proxy_size_bytes     bigint,
  priority             integer,
  worker               text,
  error                text,
  backfilled           boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS proxy_metrics_rec ON proxy_metrics(recording_id, generation);
CREATE INDEX IF NOT EXISTS proxy_metrics_started ON proxy_metrics(started_at DESC);

-- Recordings that are already indexed when this is installed: fill what the database already knows.
INSERT INTO index_metrics(recording_id, generation, rel_path, filename, original_size_bytes, duration_s, n_frames, codec, width, height,
                          index_started_at, index_ended_at, status, backfilled)
SELECT r.id, r.generation, r.rel_path, r.filename, r.size_bytes, r.duration_s, r.n_frames, r.codec, r.width, r.height,
       CASE WHEN r.generation > 1 THEN r.last_change_seen_at ELSE r.first_seen_at END,
       CASE WHEN r.state = 'COMPLETE' THEN (SELECT max(e.at) FROM recording_events e WHERE e.recording_id = r.id AND e.kind = 'ACCEPTED') END,
       CASE WHEN r.state = 'COMPLETE' AND EXISTS (SELECT 1 FROM recording_events e WHERE e.recording_id = r.id AND e.kind = 'ACCEPTED') THEN 'indexed'
            WHEN r.state IN ('INVALID','INCOMPLETE_SUSPECT') THEN 'rejected'
            ELSE 'waiting' END,
       true
FROM recordings r
ON CONFLICT (recording_id, generation) DO NOTHING;

-- Previews that are already built: take the times from the job that made them (the size is read from the file by the worker afterwards).
INSERT INTO proxy_metrics(job_id, attempt, recording_id, generation, filename, kind, queued_at, started_at, ended_at, outcome, took_s, frames, method, priority, backfilled)
SELECT j.id, j.attempts, r.id, r.generation, r.filename, 'full', j.run_after, COALESCE(j.started_at, j.created_at), j.finished_at, 'succeeded',
       CASE WHEN j.finished_at IS NOT NULL AND j.started_at IS NOT NULL THEN EXTRACT(EPOCH FROM (j.finished_at - j.started_at)) END,
       (j.result->>'frames')::bigint, j.result->>'method', j.priority, true
FROM recordings r
JOIN LATERAL (SELECT * FROM jobs jj
              WHERE jj.type = 'proxy' AND jj.state = 'succeeded' AND jj.payload->>'chunk_id' IS NULL
                AND (jj.payload->>'recording_id')::bigint = r.id AND jj.result->>'frames' IS NOT NULL
              ORDER BY jj.finished_at DESC NULLS LAST LIMIT 1) j ON true
WHERE r.proxy_status = 'ready';
