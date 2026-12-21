# Opening a recording with no wait: using the live capture as its preview

While a recording is being written, AirCast already makes a small preview of it (the "live capture", see GROWING_FILES.md). When the
recording is finished, the preview job now tries to JOIN those parts into the recording's preview (seconds) instead of decoding the
whole original again (minutes). It is used only if it matches the file exactly:

* the capture ended cleanly and the file did not change afterwards (same size as when the capture ended);
* the parts are numbered without a gap and their frames add up to exactly the recording's frame count (and to the capture's own exact frame table);
* the joined file has exactly that many frames and frame k sits at k/fps within 2 ms, measured on the result.

Anything else: the log says why (`the live capture is not used as the preview (...)`) and the preview is built from the original as before.
Nothing is lost by a decline, it is only slower. `AIRCAST_LIVE_PROMOTE_PROXY=false` switches the feature off.

## To get this for EVERY recording
By default only 2 recordings are captured at once. Set `AIRCAST_LIVE_PREVIEW_MAX` to the number of channels that record at the same time.

**Cost, check before you raise it**
* CPU: one steady FFmpeg per captured recording (a small picture, plus a read of the growing file from the NAS).
* Disk (copy mode, which AirCast picks when the stream allows it): the capture keeps a full copy of the original in `live/` until it is removed
  (6 hours after the recording is finished). For a 50 Mbit/s stream that is about 22 GB per recording hour per channel. AirCast switches to the
  re-encoded capture when free disk falls near the limit, but plan the space. `AIRCAST_LIVE_CAPTURE_MODE=transcode` avoids the full copies
  (the re-encoded capture is smaller, at `AIRCAST_LIVE_PREVIEW_HEIGHT`), but instant clips are then cut from the re-encoded picture.
* Picture size: in copy mode the preview is 360p. In transcode mode it is `live_preview_height` (720 by default). A normal preview is 540p.

Only recordings that were seen growing are captured. A file that appears whole (or was already finished when AirCast started) is built from the original as before.
