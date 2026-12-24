-- Live recording selection (used when AIRCAST_LIVE_RECORD_ALL=off).
ALTER TABLE recordings ADD COLUMN IF NOT EXISTS live_selected boolean NOT NULL DEFAULT false;
