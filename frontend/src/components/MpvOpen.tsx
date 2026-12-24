import { useState } from "react";
import { api, Chunk, Recording } from "../api";
import { defaultNasRoot, detectOs, mpvCommand, mpvUrl, PcOs, startSeconds } from "../mpvPieces";

const ROOT_KEY = "aircast.mpv.nasroot";          // where the NAS folder is on THIS PC (kept in this browser)
const readRoot = () => { try { return localStorage.getItem(ROOT_KEY) || ""; } catch { return ""; } };

/** "Open in mpv": one click starts mpv on the original file, paused at the playhead (needs the one-time installer on the PC).
 *  Under it, the same thing as a command to copy, with the path as this PC sees it. */
export default function MpvOpen({ rec, chunk, cur, fps }: { rec: Recording; chunk: Chunk; cur: number; fps: number }) {
  const [os] = useState<PcOs>(detectOs);
  const [root, setRoot] = useState(readRoot);
  const [info, setInfo] = useState<{ rel: string; secs: number } | null>(null);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState(false);

  const openNow = async () => {
    setErr(""); setCopied(false);
    try {
      const target = chunk.recording_id === rec.id ? rec : await api<Recording>("GET", `/api/recordings/${chunk.recording_id}`);     // the file under the playhead
      const p = { rel: target.rel_path, secs: startSeconds(cur - chunk.start, fps) };
      setInfo(p);
      window.location.href = mpvUrl(p.rel, p.secs);
    } catch (e: any) { setErr(e.message || "could not find the file"); }
  };
  const saveRoot = (v: string) => { setRoot(v); try { localStorage.setItem(ROOT_KEY, v); } catch { /* not kept */ } };
  const cmd = info ? mpvCommand(os, root, info.rel, info.secs) : "";
  const copy = async (el: HTMLInputElement | null) => {
    try { await navigator.clipboard.writeText(cmd); setCopied(true); return; } catch { /* plain http: the clipboard API is not available */ }
    if (el) { el.select(); try { setCopied(document.execCommand("copy")); } catch { setCopied(false); } }
  };
  let box: HTMLInputElement | null = null;
  return (
    <span style={{ display: "contents" }}>
      <button className="ghost" onClick={openNow} title="Open the original file in mpv at the playhead, to mark exact In/Out there">Open in mpv</button>
      {err && <span className="error" role="alert" style={{ marginLeft: 8 }}>{err}</span>}
      {info && (
        <div className="pieces" style={{ flexBasis: "100%", marginTop: 8 }}>
          <div className="small">If mpv did not open, run this on your PC (it needs the one-time mpv setup, see “My mpv token”):</div>
          <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
            <input className="mono" style={{ flex: 1 }} readOnly value={cmd} ref={(e) => { box = e; }} onFocus={(e) => e.currentTarget.select()} aria-label="mpv command" />
            <button onClick={() => copy(box)}>{copied ? "Copied" : "Copy"}</button>
            <button className="ghost" onClick={() => setInfo(null)} aria-label="Close">✕</button>
          </div>
          <label className="small" style={{ display: "block", marginTop: 6 }}>NAS folder on this PC
            <input className="mono" value={root} placeholder={defaultNasRoot(os)} onChange={(e) => saveRoot(e.target.value)} /></label>
        </div>
      )}
    </span>
  );
}
