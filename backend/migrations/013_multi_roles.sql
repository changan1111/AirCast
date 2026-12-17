-- 1.10.0: a user can hold several roles. `roles` is the source of truth; `role` stays as the user's
-- highest role (admin > approver > editor) so older queries, reports and tools keep working.
ALTER TABLE users ADD COLUMN IF NOT EXISTS roles text[];
UPDATE users SET roles = ARRAY[role] WHERE roles IS NULL;

CREATE OR REPLACE FUNCTION users_sync_roles() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.role IS DISTINCT FROM OLD.role AND NEW.roles IS NOT DISTINCT FROM OLD.roles THEN
    NEW.roles := ARRAY[NEW.role];                       -- legacy code that only sets `role`
  END IF;
  IF NEW.roles IS NULL OR cardinality(NEW.roles) = 0 THEN
    NEW.roles := ARRAY[NEW.role];                       -- legacy inserts that only set `role`
  END IF;
  NEW.roles := ARRAY(SELECT DISTINCT r FROM unnest(NEW.roles) AS r ORDER BY r);
  NEW.role := CASE WHEN 'admin' = ANY(NEW.roles) THEN 'admin'
                   WHEN 'approver' = ANY(NEW.roles) THEN 'approver'
                   ELSE 'editor' END;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS users_sync_roles_trg ON users;
CREATE TRIGGER users_sync_roles_trg BEFORE INSERT OR UPDATE ON users
  FOR EACH ROW EXECUTE FUNCTION users_sync_roles();

ALTER TABLE users ALTER COLUMN roles SET NOT NULL;
ALTER TABLE users ADD CONSTRAINT users_roles_valid
  CHECK (cardinality(roles) >= 1 AND roles <@ ARRAY['admin','editor','approver']);
