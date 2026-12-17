-- Stacked 9:16 export (clip A on top, explanation text row, clip B below).
-- NULL for every ordinary export. Holds the layout, the explanation text, the audio choice and the planned segments of clip B.
-- These exports keep preset = 'vertical' (same output size, publishing rules and thumbnails as any 9:16 clip).
ALTER TABLE exports ADD COLUMN stack jsonb;
