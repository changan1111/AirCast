import { useEffect, useState } from "react";
import { api, fmtBytes, Recording } from "../api";

interface Found { rel_path: string; filename: string; size_bytes: number; recorded_at: string }
const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

/** Pull one older recording (outside the 3-day index) back in by picking its date, and remove it again when finished. */
export default function OlderRecordings({ onChanged }: { onChanged: () => void }) {
  const [open, setOpen] = useState(false), [date, setDate] = useState(""), [files, setFiles] = useState<Found[] | null>(null);
  const [mine, setMine] = useState<Recording[]>([]), [busy, setBusy] = useState(""), [err, setErr] = useState("");

  const loadMine = () => api<{ items: Recording[] }>("GET", "/api/recordings?pinned=true&state=all&limit=100").then((d) => setMine(d.items)).catch(() => {});
  useEffect(() => { if (open) loadMine(); }, [open]);

  const find = async (d: string) => {
    setDate(d); setFiles(null); setErr("");
    if (!d) return;
    setBusy("find");
    try { setFiles((await api<{ items: Found[] }>("GET", `/api/recordings/archive/files?date=${d}`)).items); }
    catch (e: any) { setErr(e.message); }
    setBusy("");
  };
  const pull = async (f: Found) => {
    setBusy(f.rel_path); setErr("");
    try { await api("POST", "/api/recordings/archive/pull", { rel_path: f.rel_path }); setFiles((x) => (x || []).filter((y) => y.rel_path !== f.rel_path)); await loadMine(); onChanged(); }
    catch (e: any) { setErr(e.message); }
    setBusy("");
  };
  const remove = async (r: Recording) => {
    if (!window.confirm(`Remove "${r.filename}" from AirCast? The file on the NAS is not touched, and clips already made stay.`)) return;
    setBusy("rm" + r.id); setErr("");
    try { await api("DELETE", `/api/recordings/${r.id}/pin`); await loadMine(); onChanged(); }
    catch (e: any) { setErr(e.message); }
    setBusy("");
  };

  return (
    <div style={{ margin: "6px 0 14px" }}>
      <button className="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide older recordings" : "Older recordings…"}</button>
      {open && (
        <div className="card" style={{ marginTop: 8, minWidth: 0 }}>
          <p className="muted small" style={{ marginTop: 0 }}>AirCast keeps the last 3 days. Pick a date to bring an older recording back; it stays until you remove it. The file on the NAS is never changed.</p>
          <label>Date <input type="date" value={date} onChange={(e) => find(e.target.value)} /></label>
          {busy === "find" && <p className="muted small">Looking on the NAS…</p>}
          {err && <div className="error" role="alert">{err}</div>}
          {files && files.length === 0 && <p className="muted small">No older recordings found for that day.</p>}
          {files && files.map((f) => (
            <div key={f.rel_path} className="btnrow">
              <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>{f.filename}</span>
              <span className="muted small">{clock(f.recorded_at)} · {fmtBytes(f.size_bytes)}</span>
              <button disabled={!!busy} onClick={() => pull(f)}>{busy === f.rel_path ? "Adding…" : "Add"}</button>
            </div>
          ))}
          {mine.length > 0 && <h4 style={{ margin: "16px 0 4px" }}>Pulled in by hand</h4>}
          {mine.map((r) => (
            <div key={r.id} className="btnrow">
              <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>{r.filename}</span>
              <span className="muted small">{r.state === "COMPLETE" ? "Ready" : "Checking…"}</span>
              <button className="ghost" disabled={!!busy} onClick={() => remove(r)}>Remove</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
