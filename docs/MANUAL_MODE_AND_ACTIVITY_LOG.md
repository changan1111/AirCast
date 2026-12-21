# Manual index/preview mode and the preview activity log

## Manual mode: `AIRCAST_INDEX_PROXY_MODE=manual` (default `auto`)
One setting controls both **indexing** and **previews (proxies)**.

* **auto** (default): as always.
* **manual**: a finished file on the NAS is not indexed and gets no preview until an editor selects it. The Recordings page shows a right pane,
  **Today's files** (every file recorded today, indexed or not, with where it stands). Tick files, press **Index & preview (N)**. Those files are indexed and their
  previews are built, newest first, ahead of the automatic ones (priority 60+; an editor who is waiting is 50). A file that is already indexed but has no preview gets its preview queued.
  Selected files are "pulled in by hand": they stay in the index until an editor removes them (like older recordings pulled in from the archive).
* **Live screen and instant clips** depend on the index (they follow files that are being written). With `AIRCAST_MANUAL_TRACK_LIVE=true` (default) a file modified within the last
  `stable_seconds` is still followed in manual mode, so Live keeps working. It gets no automatic preview, and once finished it is checked and indexed like any file that was being recorded.
  Set it to `false` for strictly nothing unless ticked (then Live shows only files you ticked).
* Switching the mode needs a restart of the API, worker and indexer. Files already indexed stay as they are; only new files follow the new rule.
* `AIRCAST_NAS_EXTENSIONS` is not affected.

## Preview activity log
`<AIRCAST_DATA_DIR>/logs/proxy_activity.log`: one line per event, written by the worker, read by the API for the **Preview activity** strip on the Recordings page.

    2026-12-21T10:15:03+05:30 | START | job=812 | rec=45 | file=281126_TPK.mxf | kind=full
    2026-12-21T10:15:23+05:30 | PROGRESS | job=812 | pct=30
    2026-12-21T10:16:01+05:30 | DONE | job=812 | rec=45 | file=281126_TPK.mxf | kind=full | took=58s | frames=89000 | method=parallel x8

* `kind` = `full` (the whole preview) or `window` (a one-minute part). `method` = `single`, `parallel xN` or `live capture`.
* Events: START, PROGRESS (every 10 %), DONE, FAIL, CANCEL, RETRY, DEFER, WORKER_START. A START with no end is shown as "being made now", unless the worker restarted since
  (shown as *Interrupted*) or it is older than 6 hours.
* `AIRCAST_ACTIVITY_LOG_MAX_MB` (default 5): a new file is started after this size; the old one is kept as `proxy_activity.log.1`.
* To follow it by hand: `tail -f "<data dir>/logs/proxy_activity.log"`.
