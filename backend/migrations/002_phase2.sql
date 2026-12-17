-- AirCast Phase 2: movable crop (already in exports.crop_pos), thumbnails, title/description, review & approval, optional branding.
CREATE TABLE branding_assets (
  id           bigserial PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('logo','intro','outro')),
  name         text NOT NULL,
  filename     text NOT NULL,                 -- original upload name (display only)
  path         text NOT NULL,                 -- local disk (never client-supplied)
  sha256       text NOT NULL,
  size_bytes   bigint NOT NULL,
  width        integer,
  height       integer,
  duration_s   double precision,
  has_audio    boolean,
  uploaded_by  bigint REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz
);
CREATE INDEX branding_assets_kind ON branding_assets(kind) WHERE deleted_at IS NULL;

CREATE TABLE branding_templates (
  id          bigserial PRIMARY KEY,
  name        text NOT NULL,
  description text,
  is_default  boolean NOT NULL DEFAULT false,   -- pre-selected in the UI; branding is never forced
  active      boolean NOT NULL DEFAULT true,
  config      jsonb NOT NULL,
  version     integer NOT NULL DEFAULT 1,
  created_by  bigint REFERENCES users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX branding_templates_name ON branding_templates(lower(name)) WHERE active;

ALTER TABLE exports
  ADD COLUMN title                text,
  ADD COLUMN description          text,
  ADD COLUMN branding_template_id bigint REFERENCES branding_templates(id),
  ADD COLUMN branding             jsonb,          -- frozen, resolved snapshot used for the render (reproducible)
  ADD COLUMN lower_third_text     text,
  ADD COLUMN main_start_frame     integer NOT NULL DEFAULT 0,   -- index of the first clip frame inside the output (after intro)
  ADD COLUMN total_frames         integer,        -- output frames incl. intro/outro
  ADD COLUMN thumbnail_path       text,
  ADD COLUMN thumbnail_source     text CHECK (thumbnail_source IN ('auto','frame','upload')),
  ADD COLUMN thumbnail_frame      integer,
  ADD COLUMN thumbnail_candidates jsonb,
  ADD COLUMN review_state         text NOT NULL DEFAULT 'draft' CHECK (review_state IN ('draft','submitted','approved','rejected')),
  ADD COLUMN review_checklist     jsonb,
  ADD COLUMN submitted_by         bigint REFERENCES users(id),
  ADD COLUMN submitted_at         timestamptz,
  ADD COLUMN reviewed_by          bigint REFERENCES users(id),
  ADD COLUMN reviewed_at          timestamptz,
  ADD COLUMN review_note          text,
  ADD COLUMN metadata_updated_at  timestamptz;
CREATE INDEX exports_review ON exports(review_state, finished_at DESC) WHERE state = 'ready';
