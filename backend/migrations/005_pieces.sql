-- Several In/Out pieces joined into one clip (possibly from different recordings).
-- NULL for ordinary single-range exports. The joined segment plan itself stays in exports.segments.
ALTER TABLE exports ADD COLUMN pieces jsonb;
