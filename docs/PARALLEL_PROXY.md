# Parallel preview build (optional, off by default)

`AIRCAST_PROXY_PARALLEL_WORKERS=N` (default 1 = off). With N > 1 a full preview is built by N FFmpeg processes, each making one part
of the recording; the parts are joined and the audio is encoded once. Recordings shorter than 2 minutes are always built the old way,
and no part is shorter than 60 seconds.

**Frame accuracy.** Each part is cut with the same method as clips and exports (seek a few frames before the part, then trim by frame
count). Every part except the last must contain exactly the frames asked for, and the joined file must contain exactly the sum.
If anything differs, the build falls back to the single-process method automatically (a warning is logged).

**Before switching it on**, run `tools/parallel_proxy_check.py <recording> --workers N` on one of your recordings (see the file header).
It builds both ways and compares every frame. Use the same N you will set.

**Cost / limits.** Temporary disk: about 0.2 MB per second of video (PCM audio in the parts; removed afterwards). CPU: N processes at
once, so exports and other jobs wait longer while a preview builds. A slow NAS limits the gain: N processes read N ranges of the file.

**Not changed:** chunk (one-minute) previews, the thumbnail strip, waveform and skim video are separate and unaffected.
