-- Chunk previews: a recording can hold several small previews, each covering one part of it (frames start_frame .. start_frame + n_frames - 1).
CREATE TABLE IF NOT EXISTS recording_chunks (
  id            bigserial PRIMARY KEY,
  recording_id  bigint NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
  generation    integer NOT NULL,
  start_frame   integer NOT NULL,
  n_frames      integer NOT NULL,
  status        text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','ready','failed')),
  path          text,
  error         text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_used_at  timestamptz
);
CREATE INDEX IF NOT EXISTS recording_chunks_rec ON recording_chunks(recording_id);
