-- View-only live preview of a recording that is still being written, and INSTANT (provisional) clips cut from its live capture.
-- Clips are never cut from the growing original. When the recording is finished AirCast re-cuts the same frames from the ORIGINAL at full
-- quality and links it (superseded_by).
ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN ('proxy','export','publish','livepreview'));
ALTER TABLE exports
  ADD COLUMN source_kind text NOT NULL DEFAULT 'file' CHECK (source_kind IN ('file','live')),
  ADD COLUMN provisional boolean NOT NULL DEFAULT false,
  ADD COLUMN superseded_by bigint REFERENCES exports(id);
