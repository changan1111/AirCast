# Applying Phase 0 results to Phase 1 settings

Phase 1 ships with PROVISIONAL defaults. Replace them with evidence from `GO_NO_GO_REPORT.md`:

| Phase 0 evidence | Phase 1 setting | Rule |
|---|---|---|
| `P0-ACC-05` recommended `seek_mode` | `AIRCAST_SEEK_MODE` | `input` if it passed; `decode` if only decode passed (slow on long files); if FAIL do not deploy |
| `P0-NAS-04` safe concurrent FFmpeg | `AIRCAST_MAX_CONCURRENT_FFMPEG` | that number or lower |
| `P0-STB-07` suggested stable seconds + watch log | `AIRCAST_STABLE_SECONDS` | that value or larger; consider `AIRCAST_EARLY_CLOSE_SECONDS` only if the successor-chunk signal was reliable in the watch log |
| `P0-CHK-02` gap/overlap at rotation | none (behaviour) | non-zero gaps mean clips across that boundary are refused by design; raise with the recorder team |
| `P0-PRB-08` audio layout | `AIRCAST_AUDIO_MODE` | `join:I,J` for specific mono tracks, `stream:N` for a stereo stream |
| `P0-PXY-07` MB/hour and speed | disk sizing, expected proxy lag | proxies are built when a chunk closes |
| Series naming | `AIRCAST_SERIES_REGEX` | must group the chunks of one recording stream; default is the parent folder |

If Phase 0 shows the MXF cannot be seeked frame-exactly in either mode, stop: Phase 1 relies on one of them.
