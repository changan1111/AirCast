-- A waiting clip may be INSTANT: cut from the live capture as soon as its Out point has been captured (provisional; the final-quality
-- version follows when the recording ends). If the capture never gets there, it falls back to waiting for the finished file.
ALTER TABLE pending_clips ADD COLUMN instant boolean NOT NULL DEFAULT false;
