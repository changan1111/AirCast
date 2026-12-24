import { useState } from "react";

/* Predefined server-settings answers. No AI and no server calls: it only shows instructions. */
type QA = { q: string; vars?: string; note: string };
const QAS: QA[] = [
  { q: "How do I change the port?", vars: "AIRCAST_PORT=8080\nAIRCAST_PUBLIC_BASE_URL=\"http://SERVER-NAME:8080\"", note: "Open the new port in the firewall (Windows: windows\\open_firewall.bat). If Google sign-in is used, update the redirect URI in Google too. Docker: change the published ports in docker-compose.yml instead." },
  { q: "How do I give proxy building more FFmpeg power?", vars: "AIRCAST_PROXY_PARALLEL_WORKERS=2\nAIRCAST_MAX_CONCURRENT_FFMPEG=3", note: "Defaults are 1 and 2. Raise one step at a time and watch CPU and NAS load: too high makes previews slower." },
  { q: "Proxy: manual or automatic?", vars: "AIRCAST_INDEX_PROXY_MODE=manual   # or auto\nAIRCAST_PROXY_AUTO_DAYS=-1", note: "auto indexes and previews new recordings by itself. manual waits until an editor selects one. PROXY_AUTO_DAYS: -1 = build only when opened, 0 = all, 2 = last 2 days." },
  { q: "Live recording: choose files or record all?", vars: "AIRCAST_LIVE_RECORD_ALL=off   # choose on the Live screen; on = automatic", note: "" },
  { q: "How many live recordings at once?", vars: "AIRCAST_LIVE_PREVIEW_MAX=4", note: "Default 2. Each one is a continuous NAS read plus one FFmpeg." },
  { q: "Where do I put the Google client ID and secret?", vars: "AIRCAST_GOOGLE_CLIENT_ID=\"your-id\"\nAIRCAST_GOOGLE_CLIENT_SECRET=\"your-secret\"", note: "Get them from Google Cloud Console > APIs & Services > Credentials. Add this redirect URI there: <AIRCAST_PUBLIC_BASE_URL>/api/admin/publishing/oauth/youtube/callback. Never share the secret in chat or screenshots." },
  { q: "Can people approve their own clip?", vars: "AIRCAST_APPROVED_NEED_DIFFERENT_LOGIN=false", note: "true (default) needs a second person." },
  { q: "How many FFmpeg processes and workers? (all settings)", vars: "AIRCAST_MAX_CONCURRENT_FFMPEG=2     # main jobs at once\nAIRCAST_PROXY_PARALLEL_WORKERS=1    # FFmpeg processes per full preview\nAIRCAST_PREVIEW_THREADS=1           # workers only for preview windows\nAIRCAST_BACKGROUND_FFMPEG_MAX=3     # picture strip, waveform, skim video\nAIRCAST_LIVE_PREVIEW_MAX=2          # live recordings at once", note: "Values shown are the defaults. They add up, so raise one at a time and watch CPU, memory and NAS load." },
  { q: "How do I make previews faster or smaller?", vars: "AIRCAST_PROXY_PRESET=veryfast   # ultrafast = quicker, bigger files\nAIRCAST_PROXY_HEIGHT=540\nAIRCAST_PROXY_CRF=26            # higher = smaller, lower quality\nAIRCAST_PROXY_AUDIO_KBPS=128\nAIRCAST_PROXY_AUDIO_CHANNELS=2  # 1 = mono\nAIRCAST_PROXY_LOWRES=0          # 1 = faster XDCAM decode\nAIRCAST_CHUNK_PRESET=ultrafast  # 60-second preview windows\nAIRCAST_BACKGROUND_NICE=10      # low priority for full builds (Mac/Linux)", note: "Affects previews only, not exported clips. Existing previews are not rebuilt." },
  { q: "Live capture quality settings?", vars: "AIRCAST_LIVE_CAPTURE_MODE=auto   # auto, copy or transcode\nAIRCAST_LIVE_PREVIEW_HEIGHT=720\nAIRCAST_LIVE_PREVIEW_CRF=20\nAIRCAST_LIVE_PREVIEW_IDLE_S=60   # end capture after no growth", note: "Height and CRF apply when the capture is re-encoded." },
  { q: "How long are previews and exports kept?", vars: "AIRCAST_PROXY_KEEP_DAYS=7          # 0 = keep forever\nAIRCAST_EXPORT_RETENTION_DAYS=14", note: "Shorter values save disk space." },
  { q: "How do I restart the server?", note: "" },
];
const RESTART: [string, string][] = [
  ["Windows (started by hand)", "Press Ctrl+C in the AirCast window, then run:\nwindows\\start_windows.bat"],
  ["Windows (auto start), PowerShell as admin", "Get-ScheduledTask AirCast-* | Stop-ScheduledTask\nGet-CimInstance Win32_Process -Filter \"Name='python.exe'\" | ? { $_.CommandLine -match 'app\\.(worker|indexer)|uvicorn app\\.main' } | % { Stop-Process -Id $_.ProcessId -Force }\nGet-ScheduledTask AirCast-* | Start-ScheduledTask"],
  ["Mac (started by hand)", "Press Ctrl+C, then run:\nbash mac/start_mac.sh"],
  ["Mac (auto start)", "for s in api worker indexer; do launchctl kickstart -k gui/$(id -u)/com.aircast.$s; done"],
  ["Docker", "docker compose up -d --force-recreate"],
];

export default function HelpBot() {
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState<QA | null>(null);
  return (
    <div className="bot" onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      {open && (
        <div className="bot-panel" role="dialog" aria-label="Settings help">
          <div className="bot-head"><b>Settings help</b><button className="ghost" onClick={() => setOpen(false)} aria-label="Close">✕</button></div>
          <div className="bot-body">
            {!pick ? QAS.map((x) => <button key={x.q} className="bot-q" onClick={() => setPick(x)}>{x.q}</button>) : <>
              <button className="ghost" onClick={() => setPick(null)}>‹ All questions</button>
              <b>{pick.q}</b>
              {pick.vars && <>
                <div>1. On the server, open <b>.env.windows</b>, <b>.env.mac</b> or <b>.env</b> (Docker).</div>
                <div>2. Add or change:</div>
                <pre>{pick.vars}</pre>
                <div>3. Save and restart the server.</div>
                {pick.note && <div className="muted small">{pick.note}</div>}
                <button onClick={() => setPick(QAS[QAS.length - 1])}>How to restart</button>
              </>}
              {!pick.vars && RESTART.map(([t, c]) => <div key={t}><div>{t}</div><pre>{c}</pre></div>)}
            </>}
          </div>
        </div>)}
      <button className="bot-fab" aria-expanded={open} aria-label="Settings help" title="Settings help" onClick={() => setOpen(!open)}>💬</button>
    </div>
  );
}
