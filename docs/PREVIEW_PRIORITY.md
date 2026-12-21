# Preview first: what runs when, and how much

**Order of work** (lower number runs first): exports 5, live capture 20, **preview windows an editor is waiting for 30**, a full preview an editor asked for 50,
automatic full previews 100+. The picture strip, waveform and skim video are not queued jobs: they run in the API and wait while any preview window is queued or running.

* `AIRCAST_PREVIEW_THREADS` (default 1): worker threads that ONLY make preview windows, so a window never waits behind a full preview that is already running.
* `AIRCAST_CHUNK_PRESET` (default `ultrafast`): x264 speed of the 60-second windows. Fast start over small file.
* `AIRCAST_BACKGROUND_NICE` (default 10): the full preview (and each part of a parallel build) and the strip/waveform/skim FFmpeg run at lower CPU priority than windows. 0 = off. Not available on Windows.
* `AIRCAST_BACKGROUND_FFMPEG_MAX` (default 3): FFmpeg processes at once for strip + waveform + skim together. This also limits how many parts of the NAS file they read at the same time.
* `AIRCAST_MAX_CONCURRENT_FFMPEG` (default 2): worker jobs at once (unchanged). Total FFmpeg processes at most = this + preview threads + live captures + background max.
* `AIRCAST_STRIP_KEEP_DAYS` (default 14): picture strip, waveform and skim video not used for this long are deleted (a few MB per recording hour) and rebuilt when the recording is opened.

**In the editor:** opening a recording without a ready preview starts a one-minute window at the playhead (or at the time asked for); seeking to a time outside the loaded
parts asks for a window there (once per place); the full preview keeps building behind and the video switches to it on the same frame and keeps playing if it was playing.
Windows that exist are reused (a request inside one is answered at once; requests within 2 minutes of one are merged), the strip/waveform/skim files are reused until they expire.
