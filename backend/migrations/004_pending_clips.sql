-- "Clip when the recording ends": a clip requested while its recording is still being written (a growing file).
-- AirCast never cuts from a growing file (see docs/GROWING_FILES.md). It waits until the recording is finished and verified,
-- then makes the clip from the finished file through the normal checked pipeline.
CREATE TABLE pending_clips (
  id           bigserial PRIMARY KEY,
  created_by   bigint NOT NULL REFERENCES users(id),
  name         text,
  recording_id bigint NOT NULL REFERENCES recordings(id),
  in_tc        text NOT NULL,
  out_tc       text,
  until_end    boolean NOT NULL DEFAULT false,
  preset       text NOT NULL CHECK (preset IN ('landscape','vertical')),
  crop_pos     real NOT NULL DEFAULT 0.5,
  state        text NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting','created','failed','cancelled')),
  message      text,
  export_id    bigint REFERENCES exports(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  resolved_at  timestamptz,
  CHECK (until_end OR out_tc IS NOT NULL)
);
CREATE INDEX pending_clips_waiting ON pending_clips(state, recording_id) WHERE state = 'waiting';
