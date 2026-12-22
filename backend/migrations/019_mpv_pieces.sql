-- 1.12: In/Out marks set in the editor's mpv player arrive in AirCast as staged pieces.
-- (The planned number was 018, but 018_metrics.sql already exists, so this is 019.)
-- Idempotent: safe to run twice.

-- A personal token per editor PC. Only the SHA-256 hash is stored; the token is shown once, when it is made.
-- Tokens never expire; they stop working when revoked (revoked_at set) or when the user is deactivated.
CREATE TABLE IF NOT EXISTS api_tokens (
  id           bigserial PRIMARY KEY,
  user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash   text NOT NULL UNIQUE,
  label        text NOT NULL DEFAULT '',
  scope        text NOT NULL DEFAULT 'marks',
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);
CREATE INDEX IF NOT EXISTS api_tokens_user ON api_tokens(user_id) WHERE revoked_at IS NULL;

-- One staging list per editor per recording. in_frame / out_frame are on the editor's timeline (absolute frames, the same
-- numbers as Piece.in_frame / Piece.out_frame) and out_frame is EXCLUSIVE. file_in_frame / file_out_frame are the frames counted
-- from the first frame of the FILE (what mpv measured, out EXCLUSIVE); they let the absolute numbers be recomputed if the chain
-- of chunks changes, and `generation` tells when the file itself was replaced (then the staged pieces are dropped, not trusted).
CREATE TABLE IF NOT EXISTS recording_pieces (
  id              bigserial PRIMARY KEY,
  recording_id    bigint NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
  user_id         bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  position        integer NOT NULL CHECK (position >= 1),
  in_frame        bigint NOT NULL CHECK (in_frame >= 0),
  out_frame       bigint NOT NULL,
  file_in_frame   bigint NOT NULL CHECK (file_in_frame >= 0),
  file_out_frame  bigint NOT NULL,
  generation      integer NOT NULL DEFAULT 1,
  source          text NOT NULL DEFAULT 'mpv',
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (recording_id, user_id, position),
  CHECK (out_frame > in_frame),
  CHECK (file_out_frame > file_in_frame)
);
CREATE INDEX IF NOT EXISTS recording_pieces_rec_user ON recording_pieces(recording_id, user_id, position);
