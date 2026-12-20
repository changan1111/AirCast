-- 3-day index window: expired recordings are removed from the index, but clips and exports made from them stay.
ALTER TABLE recordings ADD COLUMN IF NOT EXISTS pinned boolean NOT NULL DEFAULT false;   -- an older recording an editor pulled in by hand; kept until removed by hand

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT con.conname, rel.relname FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
           WHERE con.contype = 'f' AND con.confrelid = 'recordings'::regclass AND rel.relname IN ('exports', 'pending_clips')
  LOOP
    EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', r.relname, r.conname);
  END LOOP;
END $$;

ALTER TABLE exports ALTER COLUMN anchor_recording_id DROP NOT NULL;
ALTER TABLE exports ADD CONSTRAINT exports_anchor_recording_id_fkey
  FOREIGN KEY (anchor_recording_id) REFERENCES recordings(id) ON DELETE SET NULL;
ALTER TABLE pending_clips ADD CONSTRAINT pending_clips_recording_id_fkey
  FOREIGN KEY (recording_id) REFERENCES recordings(id) ON DELETE CASCADE;
