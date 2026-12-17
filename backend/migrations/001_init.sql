-- AirCast Phase 1 schema. Applied once by `python -m app.cli migrate`.
CREATE TABLE users (
  id                   bigserial PRIMARY KEY,
  username             text NOT NULL UNIQUE CHECK (username = lower(username)),
  display_name         text NOT NULL,
  password_hash        text NOT NULL,
  role                 text NOT NULL CHECK (role IN ('admin','editor','approver')),
  is_active            boolean NOT NULL DEFAULT true,
  must_change_password boolean NOT NULL DEFAULT false,
  created_at           timestamptz NOT NULL DEFAULT now(),
  last_login_at        timestamptz
);

CREATE TABLE sessions (
  id           bigserial PRIMARY KEY,
  token_hash   text NOT NULL UNIQUE,          -- sha256 of the cookie token; the token itself is never stored
  user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf_token   text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,          -- absolute lifetime
  ip           text,
  user_agent   text,
  revoked_at   timestamptz
);
CREATE INDEX sessions_user ON sessions(user_id);

CREATE TABLE login_attempts (
  id       bigserial PRIMARY KEY,
  username text NOT NULL,
  ip       text,
  success  boolean NOT NULL,
  at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_attempts_user ON login_attempts(username, at);
CREATE INDEX login_attempts_ip ON login_attempts(ip, at);

-- Append-only audit trail (UPDATE/DELETE/TRUNCATE are rejected by triggers).
CREATE TABLE audit_log (
  id          bigserial PRIMARY KEY,
  at          timestamptz NOT NULL DEFAULT now(),
  user_id     bigint,
  username    text,
  action      text NOT NULL,
  target_type text,
  target_id   text,
  detail      jsonb NOT NULL DEFAULT '{}',
  ip          text
);
CREATE INDEX audit_at ON audit_log(at DESC);
CREATE INDEX audit_user ON audit_log(user_id, at DESC);
CREATE INDEX audit_action ON audit_log(action, at DESC);
CREATE FUNCTION audit_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_immutable();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit_immutable();

CREATE TABLE recordings (
  id                   bigserial PRIMARY KEY,
  rel_path             text NOT NULL UNIQUE,      -- relative to NAS_ROOT; clients never send paths
  filename             text NOT NULL,
  series_key           text NOT NULL,             -- groups chunks of one recording stream
  size_bytes           bigint NOT NULL,
  mtime_ns             bigint NOT NULL,
  generation           integer NOT NULL DEFAULT 1, -- bumps when size/mtime change after being seen
  first_seen_at        timestamptz NOT NULL DEFAULT now(),
  last_change_seen_at  timestamptz NOT NULL DEFAULT now(), -- indexer's own clock: when it last saw size/mtime change
  state                text NOT NULL CHECK (state IN ('UNSTABLE','COMPLETE','INVALID','INCOMPLETE_SUSPECT','MISSING')),
  state_reasons        jsonb NOT NULL DEFAULT '[]',
  validation_attempts  integer NOT NULL DEFAULT 0,
  next_validation_at   timestamptz,
  missing_scans        integer NOT NULL DEFAULT 0,
  last_scan_at         timestamptz,
  recorded_at          timestamptz,               -- file mtime (close time)
  duration_s           double precision,
  fps_num              integer,
  fps_den              integer,
  n_frames             bigint,
  n_frames_source      text CHECK (n_frames_source IN ('container','decoded')),
  width                integer,
  height               integer,
  codec                text,
  interlaced           boolean,
  sar                  text,
  start_tc             text,
  tc_drop              boolean,
  tc_start_frames      bigint,                    -- frames since 00:00:00:00 (same day)
  audio                jsonb,
  info                 jsonb,
  proxy_status         text NOT NULL DEFAULT 'none' CHECK (proxy_status IN ('none','queued','processing','ready','failed')),
  proxy_path           text,
  proxy_error          text,
  created_at           timestamptz NOT NULL DEFAULT now(),
  updated_at           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX recordings_state ON recordings(state, recorded_at DESC);
CREATE INDEX recordings_series ON recordings(series_key, recorded_at);
CREATE INDEX recordings_name ON recordings(lower(filename) text_pattern_ops);

CREATE TABLE recording_events (
  id           bigserial PRIMARY KEY,
  recording_id bigint NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
  at           timestamptz NOT NULL DEFAULT now(),
  kind         text NOT NULL,     -- ACCEPTED, HELD, REJECTED, CHANGED, MISSING, REAPPEARED, FRAME_COUNT_CORRECTED, PROXY_READY ...
  detail       text NOT NULL
);
CREATE INDEX recording_events_rec ON recording_events(recording_id, at DESC);

CREATE TABLE jobs (
  id               bigserial PRIMARY KEY,
  type             text NOT NULL CHECK (type IN ('proxy','export')),
  state            text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded','failed','cancelled')),
  priority         integer NOT NULL DEFAULT 100,           -- lower runs first
  payload          jsonb NOT NULL,
  result           jsonb,
  error            text,
  progress         real NOT NULL DEFAULT 0,
  attempts         integer NOT NULL DEFAULT 0,
  max_attempts     integer NOT NULL DEFAULT 3,
  run_after        timestamptz NOT NULL DEFAULT now(),
  dedupe_key       text,
  cancel_requested boolean NOT NULL DEFAULT false,
  locked_by        text,
  locked_at        timestamptz,
  heartbeat_at     timestamptz,
  created_by       bigint,
  created_at       timestamptz NOT NULL DEFAULT now(),
  started_at       timestamptz,
  finished_at      timestamptz
);
-- one ACTIVE job per dedupe key = duplicate prevention
CREATE UNIQUE INDEX jobs_dedupe_active ON jobs(dedupe_key)
  WHERE dedupe_key IS NOT NULL AND state IN ('queued','running');
CREATE INDEX jobs_claim ON jobs(priority, id) WHERE state = 'queued';
CREATE INDEX jobs_running ON jobs(heartbeat_at) WHERE state = 'running';
CREATE INDEX jobs_created ON jobs(created_at DESC);

CREATE TABLE exports (
  id                   bigserial PRIMARY KEY,
  job_id               bigint REFERENCES jobs(id),
  created_by           bigint NOT NULL REFERENCES users(id),
  name                 text,
  anchor_recording_id  bigint NOT NULL REFERENCES recordings(id),
  preset               text NOT NULL CHECK (preset IN ('landscape','vertical')),
  crop_pos             real NOT NULL DEFAULT 0.5 CHECK (crop_pos >= 0 AND crop_pos <= 1),
  in_frame             bigint NOT NULL,           -- absolute timecode-space frame (inclusive)
  out_frame            bigint NOT NULL,           -- exclusive
  n_frames             integer NOT NULL,
  fps_num              integer NOT NULL,
  fps_den              integer NOT NULL,
  tc_drop              boolean NOT NULL DEFAULT false,
  in_tc                text,
  out_tc               text,                      -- last included frame
  duration_s           double precision,
  segments             jsonb NOT NULL,            -- [{recording_id, generation, local_in, n_frames, rel_path}]
  dedupe_key           text NOT NULL,
  state                text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','ready','failed','cancelled','expired')),
  output_path          text,
  output_size          bigint,
  validation           jsonb,
  error                text,
  created_at           timestamptz NOT NULL DEFAULT now(),
  finished_at          timestamptz
);
CREATE INDEX exports_user ON exports(created_by, created_at DESC);
CREATE INDEX exports_dedupe ON exports(dedupe_key) WHERE state IN ('queued','running','ready');

CREATE TABLE workers (
  id           text PRIMARY KEY,
  kind         text NOT NULL,
  hostname     text,
  started_at   timestamptz NOT NULL DEFAULT now(),
  heartbeat_at timestamptz NOT NULL DEFAULT now(),
  info         jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE system_state (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
