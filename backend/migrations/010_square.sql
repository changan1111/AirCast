ALTER TABLE exports DROP CONSTRAINT exports_preset_check;
ALTER TABLE exports ADD CONSTRAINT exports_preset_check CHECK (preset IN ('landscape','vertical','square'));
ALTER TABLE pending_clips DROP CONSTRAINT pending_clips_preset_check;
ALTER TABLE pending_clips ADD CONSTRAINT pending_clips_preset_check CHECK (preset IN ('landscape','vertical','square'));
