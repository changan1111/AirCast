# Growing files (clipping while a recording is still being written)

## Decision
**AirCast does not cut from a file that is still being written.** A clip whose Out is in the future (or "until the recording ends") is
requested on the **Clip when finished** screen, and AirCast makes it automatically from the *finished, verified* file with all the usual checks.

## Why (measured, not assumed)
Test: a synthetic MXF (MPEG-2 long-GOP + audio, 25 fps, FFmpeg's own OP1a muxer) was cut off at 30 / 60 / 90 % of its bytes, which is what a
growing file looks like to a reader (no footer, no index yet). Pictures carry their frame number, so wrong frames can be seen.

| Cut | Finished file | Cut-off (growing-like) file |
|---|---|---|
| Frames that can be read | all | all up to the last complete frame (readable frames follow the bytes written) |
| Fast seek (`-ss` before `-i`), 50 frames from 2.0 s | frames 50-99, exact | **frames 33-78**: about 17 frames early, and 46-49 frames instead of 50 |
| Exact seek (decode from the start) | frames 50-99, exact | 50 frames but **one frame off** (49-98) |
| A range that crosses or lies beyond the data that exists | n/a | FFmpeg still returns the **full requested number of frames** (decoder warnings only), so a frame-count check cannot catch it |

So the file header and index of a growing file cannot be trusted for seeking, and the result *looks* right (right length, plays fine) while
showing the wrong frames. For a newsroom that is the worst kind of failure. That is why the earlier advice that growing-file cutting "is not
supported" is correct **for files of this kind**.

## What this does NOT prove
Real recorders write growing MXF differently (some write index tables as they go). Your recorder may behave better. Two tools settle it:
* `tools/live_probe/truncation_cut_test.py --file <a finished recording>`: repeats the test above on YOUR files in minutes (read-only on the original).
* `tools/live_probe/live_probe.py` during a real broadcast, then the accuracy comparison in `tools/live_probe/README.md` (Step 2).
Only if both show identical frames should live cutting be built, and then only as a `provisional` clip that is re-cut from the finished file and compared.

## What exists now: "Clip when finished"
* Screen **Clip when finished** (editors/admins). Pick the recording that is being written (it shows as not yet stable), type In and Out
  timecodes (Out may be in the future) or tick *Until the recording ends*, choose 16:9 or 9:16.
* The indexer checks waiting requests after every scan. When the recording is **complete**, its preview is built and verified, AirCast turns the request into
  a normal export (same planner, same frame checks, multi-chunk joining). Until then the request shows why it waits.
* If the Out lies beyond the end of this file (the broadcast rolled into the next chunk), the request waits for the next chunk to finish and joins them.
  Missing or non-continuous chunks never produce a clip; after `AIRCAST_PENDING_MAX_WAIT_MINUTES` (6 hours) the request fails with the reason.
* Timecodes are matched to the finished file's start timecode and frame rate. Recordings that pass midnight are handled.
* Delay: the clip appears after the file closes (`AIRCAST_STABLE_SECONDS`, or sooner when a following chunk already exists) plus preview time.
  For continuous baseband recording in short chunks this is minutes. If you need seconds, that is the feature that needs your recorder's help (see above).


## Live capture, live preview and INSTANT clips
Direct cutting from the growing file is still never done. Instead AirCast makes its own frame-counted copy of the recording while it is written, and cuts from that.
* **Capture:** for a recording seen growing, the worker starts FFmpeg with `-follow 1` and reads the file **sequentially from its first byte** (no seeking, which is what goes wrong).
  A table (`frames.json`) records the exact frame count and first-frame position of every finished 4-second part, so frame N of the capture is frame N of the file.
* **Capture mode** (`AIRCAST_LIVE_CAPTURE_MODE`, default `auto`):
  * **copy** (what `auto` tries first): the ORIGINAL picture and sound are copied unchanged into Matroska parts, so an instant clip has the same quality as a normal clip.
    Parts start at a key frame, so this is frame-exact only for closed-GOP or intra-only streams. The worker checks the first parts (decodable frames must equal packets) and
    **falls back to the re-encoded capture automatically** if not. Measured: open-GOP MPEG-2 lost 8 of 250 frames when copied (silently), closed-GOP lost none.
    A small 360p preview is made in the same pass. Needs disk about the size of the recording (tens of GB for 4 hours); it also switches to re-encode if the disk gets nearly full.
  * **transcode**: a re-encoded H.264 capture (`LIVE_PREVIEW_HEIGHT`, default 720p) that also serves as the preview. A little softer, much less disk.
* **Preview:** the Clip when finished screen plays the small preview parts a few seconds behind the recording.
* **Instant clip:** In/Out (both already inside the capture) -> the covering parts are joined losslessly -> cut with the SAME export command and the SAME checks as a normal export.
  Ready within seconds, marked **provisional**.
* **Final clip:** when the recording is finished and verified, AirCast also cuts the same frames from the ORIGINAL file and links it (`superseded_by`). In copy mode both clips come from the
  same picture; in transcode mode the provisional one is re-encoded twice (a little softer, most visible in 9:16).
* **Measured** (synthetic growing MXF, real-time writer): first part 12 to 15 seconds after the file starts growing, then the capture stays about 4 to 8 seconds behind the recording.
  End to end tests on a real growing file, in BOTH modes: every frame captured exactly once (250 of 250) and a 50-frame instant clip decodes to exactly the frames asked for (60 to 109).
* **Cost:** one steady read of the file plus FFmpeg per recording (`LIVE_PREVIEW_MAX`, default 2) in dedicated worker threads, so exports are never starved. Copy mode uses little CPU (only the small
  preview is encoded); transcode mode encodes the whole picture continuously. Measure on your machine during Phase 0. Switch off: `AIRCAST_LIVE_PREVIEW_ENABLED=false`.
* **Not proven on your recorder:** it assumes the recorder writes the file's header first and then keeps appending, and that the stream is closed-GOP or intra-only for copy mode (the check
  covers the GOP part). Checked on FFmpeg-written MXF only. Try it on a real live recording.
* **Limits:** the Out point must already be inside the capture (a few seconds behind the live edge); an Out in the future is saved as a "Clip when finished" request instead.
  A recording that pauses writing for more than `LIVE_PREVIEW_IDLE_S` (60 s) restarts its capture from the start of the file.

## So: will "cut while recording" work?
| You want | Works? |
|---|---|
| See which file is recording and watch it nearly live | **Yes** |
| A clip file within seconds while the recording continues (4-hour recordings included) | **Yes**: instant clip, provisional, from the live capture |
| The full-quality clip from the original | **Yes**, made automatically when the recording ends |
| Out in the future | **Yes**: saved as a request, made when the recording reaches it (captured) or ends |
| Cutting the growing original file itself | **No**, deliberately (wrong frames) |
