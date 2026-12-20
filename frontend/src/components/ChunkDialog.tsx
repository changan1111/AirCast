import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, Recording } from "../api";

/** "10:30", "1:05:30" or plain seconds -> seconds, or null when it cannot be read. */
export function parseTime(t: string): number | null {
  const s = t.trim();
  if (!s) return null;
  const parts = s.split(":").map((x) => x.trim());
  if (parts.length > 3 || parts.some((x) => !/^\d+(\.\d+)?$/.test(x))) return null;
  return parts.reduce((acc, x) => acc * 60 + Number(x), 0);
}

/** Quick clip: the editor types the start and end found in the desktop player; only that part (plus 30 s each side) is prepared for the browser. */
export default function ChunkDialog({ rec, onClose, onDone }: { rec: Recording; onClose: () => void; onDone?: (startSeconds: number) => void }) {
  const nav = useNavigate();
  const [a, setA] = useState(""), [b, setB] = useState(""), [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const go = async () => {
    const s0 = parseTime(a), s1 = parseTime(b);
    if (s0 == null || s1 == null) { setErr("Type the times like 15:00 or 1:05:30."); return; }
    if (s1 <= s0) { setErr("The end must be after the start."); return; }
    setBusy(true); setErr("");
    try { await api("POST", `/api/recordings/${rec.id}/proxy-window`, { start_s: s0, end_s: s1 }); if (onDone) onDone(s0); else nav(`/rec/${rec.id}?t=${s0}`); }
    catch (e: any) { setErr(e.message); setBusy(false); }
  };
  return (
    <div role="dialog" aria-modal="true" aria-label="Quick clip" onClick={onClose}
         style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,.45)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 50 }}>
      <div className="card" onClick={(e) => e.stopPropagation()} style={{ width: "min(420px, 92vw)" }}>
        <h3 style={{ marginTop: 0 }}>Quick clip</h3>
        <p className="muted small" style={{ marginTop: 0 }}>{rec.filename}<br />Type the start and end you found in the player (time from the start of the file). Only that part, plus 30 seconds on each side, is prepared.</p>
        <label>Start <input value={a} onChange={(e) => setA(e.target.value)} placeholder="15:00" autoFocus onKeyDown={(e) => e.key === "Enter" && go()} /></label>{" "}
        <label>End <input value={b} onChange={(e) => setB(e.target.value)} placeholder="18:00" onKeyDown={(e) => e.key === "Enter" && go()} /></label>
        {err && <div className="error" role="alert" style={{ marginTop: 8 }}>{err}</div>}
        <div className="btnrow" style={{ marginTop: 12 }}>
          <button disabled={busy} onClick={go}>{busy ? "Starting…" : "Prepare and open"}</button>
          <button className="ghost" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </div>
  );
}
