"""Settings from environment (prefix AIRCAST_). Defaults marked PROVISIONAL must be set from Phase 0 evidence."""
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AIRCAST_", env_file=None, extra="ignore")

    database_url: str = "postgresql://aircast:aircast@localhost:5432/aircast"

    # --- NAS (read-only) ---
    nas_root: Path = Path("/nas/recordings")
    frontend_dir: str = ""                # set (no-Docker setup) to serve the built web screens from the API itself
    nas_extensions: str = ".mxf"
    nas_recursive: bool = True
    series_regex: str = ""             # optional: regex with named group 'series' on the filename; default = parent folder
    nas_require_readonly: bool = True  # refuse to start indexer/worker if the NAS root is writable

    # --- local storage ---
    data_dir: Path = Path("/data")
    min_free_gb: float = 20.0
    export_retention_days: int = 14
    # Preview (proxy) files. Recent recordings get one automatically; older ones are built the moment an editor opens them.
    proxy_auto_days: int = 2           # build proxies automatically only for recordings from the last N days. 0 = every recording, -1 = never (built only when somebody opens the recording)
    proxy_keep_days: int = 7           # delete a proxy not opened for N days (rebuilt on demand). 0 = keep forever

    # --- FFmpeg ---
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    seek_mode: str = "input"           # PROVISIONAL: from Phase 0 P0-ACC-05 (input | decode)
    audio_mode: str = "auto"           # auto | stream:N | join:I,J
    max_concurrent_ffmpeg: int = 2     # PROVISIONAL: from Phase 0 P0-NAS-04
    proxy_parallel_workers: int = 1    # 1 = off (one FFmpeg builds the whole preview). N>1 = N FFmpeg processes each build one part, then join: much faster on a machine with spare cores and a fast NAS. Needs temp disk (about 0.2 MB per second of video). Check first on your files with tools/parallel_proxy_check.py. Also raise AIRCAST_MAX_CONCURRENT_FFMPEG only if the CPU stays idle
    proxy_height: int = 540
    proxy_crf: int = 26
    proxy_audio_kbps: int = 128        # audio bitrate of preview proxies (24-192). 64 is fine for speech and saves ~half of the audio size
    proxy_audio_channels: int = 2      # 2 = stereo, 1 = mono (smaller)
    index_proxy_mode: str = "auto"     # auto = as always: new recordings are indexed and previews are built by themselves. manual = nothing new is indexed or previewed until an editor selects it in the Recordings page (right pane, "Today's files")
    manual_track_live: bool = True     # manual mode only: still follow a file that is being recorded RIGHT NOW (so the Live screen and instant clips keep working). It gets no automatic preview. False = strictly nothing unless selected
    activity_log_max_mb: int = 5       # the preview activity log (data/logs/proxy_activity.log) starts a new file after this size (0 = never)
    chunk_preset: str = "ultrafast"    # x264 speed for the first and on-demand 60-second preview windows: fastest start matters more than file size
    preview_threads: int = 1           # worker threads that ONLY make preview windows, so a window never waits behind a running full preview
    background_nice: int = 10          # full-preview builds and the picture strip / waveform / skim video run at lower CPU priority than preview windows (0 = off; Linux/macOS)
    background_ffmpeg_max: int = 3     # most FFmpeg processes at once for the picture strip, waveform and skim video together (they also pause while a preview window is waiting)
    strip_keep_days: int = 14          # picture strip, waveform and skim video are deleted after this many days without use (rebuilt when somebody opens the recording)
    proxy_preset: str = "veryfast"     # x264 speed for preview proxies: ultrafast is ~35% quicker than veryfast, files are larger
    proxy_lowres: int = 0              # 0 = off (default). 1 = decode MPEG-2 (XDCAM) at half size: faster preview builds. Ignored for other codecs. Cuts/exports never use it
    index_keep_days: int = 3           # keep only today and the previous N-1 calendar days in the index (midnight in AIRCAST_TIMEZONE). 0 = keep everything. Older recordings can be pulled back in by hand; NAS files are never touched
    metrics_keep_days: int = 30        # Metrics tab: keep the index and preview timings for N days (they outlive the index window, so a week or a month can be compared). 0 = keep forever
    export_crf: int = 18
    export_x264_preset: str = "veryfast"
    verify_edges: bool = True          # compare first/last exported frame with the proxy
    max_clip_minutes: int = 60
    # --- view-only live preview of a recording still being written (never used to cut the original) + instant clips from its capture ---
    live_preview_enabled: bool = True
    live_promote_proxy: bool = True            # when a captured recording is finished, use the capture as its preview if it matches the file exactly (else the preview is built from the original as before). The preview is then the capture's size (360p in copy mode, live_preview_height in transcode mode)
    live_record_all: bool = True               # on = every growing recording is captured (up to live_preview_max). off = only those chosen on the Live screen
    approved_need_different_login: bool = True # true = the submitter cannot approve their own clip. false = the submitter may approve it directly
    live_preview_max: int = 2                  # recordings previewed at once (each one is a steady read of the file plus one FFmpeg)
    live_capture_mode: str = "auto"            # auto: keep the ORIGINAL picture (copy) when that is frame-exact, else re-encode. copy | transcode to force
    live_preview_segment_s: int = 4
    live_preview_height: int = 720             # picture height of the re-encoded capture
    live_preview_crf: int = 20
    live_preview_idle_s: int = 60              # the capture ends when the file has not grown for this long
    max_pieces: int = 20               # most In/Out pieces joined into one clip
    # --- In/Out marks sent from the editors' mpv player (routers/mpv.py) ---
    mpv_rate_per_minute: int = 60      # most requests one mpv token may make per minute
    mpv_path_map: str = ""             # optional, one PC_PREFIX=SERVER_PREFIX per line (newline-separated), used when a PC sends a path that is not already inside the NAS folder. Normally empty: the mpv script maps its own drive
    mpv_refuse_types: str = ""         # file types whose frame-exactness tools/mpv_frame_check.py could NOT prove, such as "mp4:hevc" (comma list; "*" = refuse marks from mpv for every type). Marks for them are refused instead of saving a wrong frame
    pending_max_wait_minutes: int = 360   # a "clip when finished" request that never becomes ready is given up after this long

    # --- indexer ---
    scan_interval_s: int = 30
    stable_seconds: int = 120          # PROVISIONAL: from Phase 0 watch (P0-STB-07)
    early_close_seconds: int = 0       # 0 = off. If >0: a successor chunk existing lets a file be accepted sooner
    validation_retry_s: int = 60
    validation_max_attempts: int = 10
    missing_scans_before_missing: int = 2

    # --- jobs ---
    job_lease_s: int = 90              # running job without heartbeat for this long is recovered
    job_retry_backoff_s: int = 30

    # --- security ---
    cookie_name: str = "aircast_session"
    cookie_secure: bool = True
    session_idle_minutes: int = 480
    session_absolute_hours: int = 12
    login_max_failures: int = 5
    login_window_minutes: int = 15
    min_password_length: int = 12
    token_enc_key: str = ""            # Phase 3: platform-token encryption key (32 bytes urlsafe base64)

    timezone: str = "UTC"

    # --- Phase 3: publishing (client credentials live in the environment, never in the database) ---
    public_base_url: str = "https://aircast.local"        # used to build OAuth redirect URIs
    google_client_id: str = ""
    google_client_secret: str = ""
    x_client_id: str = ""
    x_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    graph_version: str = "v25.0"
    publish_max_attempts: int = 6
    publish_waiting_max_hours: int = 48
    upload_chunk_mb: int = 8
    # --- scheduled publishing ---
    schedule_min_lead_s: int = 60              # a scheduled time must be at least this far ahead
    schedule_max_days: int = 90                # ... and at most this many days ahead
    schedule_late_grace_min: int = 60          # AirCast was down at the scheduled time: still post if no more than this late, else ask a person
    # --- performance numbers (views, likes ...) read back from the platforms ---
    metrics_enabled: bool = True
    metrics_poll_s: int = 120                  # how often the worker looks for posts that are due for a new reading
    metrics_checkpoints_h: str = "1,6,24,72,168,336,720"   # hours after posting when the numbers are read (the last one is day 30)
    metrics_min_refresh_s: int = 300           # "Refresh now" is refused when the numbers are newer than this
    meta_analytics: bool = False               # true: the Facebook/Instagram connect also asks for the analytics permissions (accounts must be reconnected)

    # --- Phase 2: branding / thumbnails ---
    font_latin: str = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
    font_tamil: str = "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf"
    max_asset_mb: int = 200            # intro/outro upload limit
    max_intro_seconds: float = 30.0
    max_logo_mb: int = 5
    max_thumb_mb: int = 5
    thumb_max_bytes: int = 2_000_000   # stored thumbnail size cap (YouTube custom thumbnails are limited to ~2 MB)

    @property
    def proxies_dir(self) -> Path:
        return self.data_dir / "proxies"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    @property
    def live_dir(self) -> Path:
        return self.data_dir / "live"

    @property
    def branding_dir(self) -> Path:
        return self.data_dir / "branding"

    @property
    def manual_mode(self):
        return (self.index_proxy_mode or "auto").strip().lower() == "manual"

    @property
    def logs_dir(self):
        return self.data_dir / "logs"

    @property
    def activity_log(self):
        return self.logs_dir / "proxy_activity.log"

    def ensure_dirs(self):
        for d in (self.logs_dir, self.proxies_dir, self.exports_dir, self.tmp_dir, self.thumbs_dir, self.live_dir, self.branding_dir / "assets",
                  self.branding_dir / "cache"):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def extensions(self):
        return tuple(e.strip().lower() for e in self.nas_extensions.split(",") if e.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings():
    get_settings.cache_clear()
