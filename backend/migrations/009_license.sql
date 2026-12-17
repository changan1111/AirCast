-- Offline signed licence. One row. install_id identifies THIS installation (a licence can be bound to it); last_seen_date only ever moves
-- forward, so setting the computer's clock back cannot extend a licence.
CREATE TABLE license_state (
  id            int PRIMARY KEY CHECK (id = 1),
  install_id    text NOT NULL,
  last_seen     date NOT NULL DEFAULT current_date,
  licence       text,
  installed_at  timestamptz,
  installed_by  bigint REFERENCES users(id)
);
INSERT INTO license_state(id, install_id) VALUES (1, upper(replace(gen_random_uuid()::text, '-', '')));
