CREATE TABLE live_markers (
  id           bigserial PRIMARY KEY,
  recording_id bigint NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
  tc           text NOT NULL,
  note         text NOT NULL DEFAULT '',
  created_by   bigint NOT NULL REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX live_markers_rec ON live_markers(recording_id, id);
