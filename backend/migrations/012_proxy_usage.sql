-- 1.9.0: remember when a preview (proxy) was last opened, so unused ones can be cleaned up and rebuilt on demand.
ALTER TABLE recordings ADD COLUMN IF NOT EXISTS proxy_last_used_at timestamptz;
