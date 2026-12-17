-- AirCast Phase 3: publishing (YouTube, Facebook Reels, Instagram Reels, X).
ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN ('proxy','export','publish'));

-- Administrator switches. EVERYTHING starts OFF.
CREATE TABLE publishing_platforms (
  platform   text PRIMARY KEY CHECK (platform IN ('youtube','facebook','instagram','x')),
  mode       text NOT NULL DEFAULT 'off' CHECK (mode IN ('off','dry_run','live')),
  config     jsonb NOT NULL DEFAULT '{}',          -- limits/defaults editable without a code change
  updated_by bigint REFERENCES users(id),
  updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO publishing_platforms(platform) VALUES ('youtube'),('facebook'),('instagram'),('x');
INSERT INTO system_state(key, value) VALUES ('publishing', '{"enabled": false}') ON CONFLICT DO NOTHING;

CREATE TABLE platform_accounts (
  id                bigserial PRIMARY KEY,
  platform          text NOT NULL REFERENCES publishing_platforms(platform),
  label             text NOT NULL,
  external_id       text NOT NULL,                 -- channel id / page id / Instagram user id / X user id
  external_name     text,
  enabled           boolean NOT NULL DEFAULT true,
  credentials_enc   bytea,                         -- AES (Fernet) encrypted JSON; key is NOT in the database
  token_expires_at  timestamptz,
  credential_status text NOT NULL DEFAULT 'ok' CHECK (credential_status IN ('ok','expiring','reauth_required','revoked')),
  status_detail     text,
  last_checked_at   timestamptz,
  last_ok_at        timestamptz,
  config            jsonb NOT NULL DEFAULT '{}',   -- per-account defaults (privacy, category, ...)
  created_by        bigint REFERENCES users(id),
  created_at        timestamptz NOT NULL DEFAULT now(),
  deleted_at        timestamptz
);
CREATE UNIQUE INDEX platform_accounts_ext ON platform_accounts(platform, external_id) WHERE deleted_at IS NULL;

CREATE TABLE oauth_states (
  state         text PRIMARY KEY,
  platform      text NOT NULL,
  user_id       bigint NOT NULL REFERENCES users(id),
  code_verifier text,
  result_enc    bytea,                              -- pending page/account choices (encrypted)
  created_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL
);

CREATE TABLE publications (
  id            bigserial PRIMARY KEY,
  export_id     bigint NOT NULL REFERENCES exports(id),
  account_id    bigint NOT NULL REFERENCES platform_accounts(id),
  platform      text NOT NULL,
  mode          text NOT NULL CHECK (mode IN ('live','dry_run')),
  state         text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','waiting','published','failed','cancelled','needs_attention','dry_run_done')),
  job_id        bigint REFERENCES jobs(id),
  metadata      jsonb NOT NULL,                     -- exactly what is sent to the platform
  state_data    jsonb NOT NULL DEFAULT '{}',        -- resumable progress: session/container/media ids. Never secrets.
  external_id   text,
  external_url  text,
  attempts      integer NOT NULL DEFAULT 0,
  error_class   text,
  last_error    text,
  warnings      jsonb NOT NULL DEFAULT '[]',
  requested_by  bigint REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  started_at    timestamptz,
  finished_at   timestamptz,
  next_run_at   timestamptz
);
-- One live publication per export + account: this is the duplicate-publishing guard.
CREATE UNIQUE INDEX publications_live ON publications(export_id, account_id)
  WHERE state IN ('queued','running','waiting','published','needs_attention');
CREATE INDEX publications_export ON publications(export_id);
CREATE INDEX publications_state ON publications(state, created_at DESC);
