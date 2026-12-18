-- 1.11.0: editor alert badge (dismiss a failure or a rejection) and saved title / description templates.

-- When the editor pressed Dismiss on a failed export or a rejected clip. A new failure or a new rejection (later than this moment) counts again.
ALTER TABLE exports ADD COLUMN IF NOT EXISTS alert_ack_at timestamptz;

-- Saved text for titles and descriptions: hashtags, channel sign-off lines, standard disclaimers. Any language (UTF-8), Tamil included.
CREATE TABLE IF NOT EXISTS text_templates (
  id         bigserial PRIMARY KEY,
  name       text NOT NULL,
  platform   text NOT NULL DEFAULT 'any' CHECK (platform IN ('any','youtube','facebook','instagram','x')),
  kind       text NOT NULL DEFAULT 'description' CHECK (kind IN ('title','description')),
  body       text NOT NULL,
  created_by bigint REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS text_templates_platform ON text_templates(platform, kind);
