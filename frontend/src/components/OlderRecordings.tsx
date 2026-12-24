import { useEffect, useState } from "react";
import { api, fmtBytes, Recording } from "../api";

interface Found { rel_path: string; filename: string; size_bytes: number; recorded_at: string }
const clock = (iso: string) => new Date(iso).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });

/** Pull one older recording (outside the 3-day index) back in by picking its date, and remove it again when finished. */
export default function OlderRecordings({ onChanged }: { onChanged: () => void }) {
  const [open, setOpen] = useState(false), [date, setDate] = useState(""), [to, setTo] = useState(""), [q, setQ] = useState("");
  const [files, setFiles] = useState<Found[] | null>(null), [total, setTotal] = useState(0), [picked, setPicked] = useState<string[]>([]);
  const [mine, setMine] = useState<Recording[]>([]), [busy, setBusy] = useState(""), [err, setErr] = useState("");
  const loadMine = () => api<{ items: Recording[] }>("GET", "/api/recordings?pinned=true&state=all&limit=100").then((d) => setMine(d.items)).catch(() => {});
  useEffect(() => { if (open) loadMine(); }, [open]);

  const find = async () => {
    if (!date) return;
    setBusy("find"); setFiles(null); setPicked([]); setErr("");
    try {
      const p = new URLSearchParams({ date, date_to: to || date });
      if (q.trim()) p.set("q", q.trim());
      const d = await api<{ items: Found[]; total: number }>("GET", `/api/recordings/archive/files?${p}`);
      setFiles(d.items); setTotal(d.total);
    } catch (e: any) { setErr(e.message); }
    setBusy("");
  };
  const addPicked = async () => {
    setBusy("add"); setErr("");
    const failed: string[] = [];
    for (const rel of picked) {
      try { await api("POST", "/api/recordings/archive/pull", { rel_path: rel }); setFiles((x) => (x || []).filter((y) => y.rel_path !== rel)); setTotal((n) => n - 1); }
      catch (e: any) { failed.push(rel); setErr(`${rel}: ${e.message}`); }
    }
    setPicked(failed); await loadMine(); onChanged(); setBusy("");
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
          <p className="muted small" style={{ marginTop: 0 }}>AirCast keeps the last 3 days. Search by date to bring older recordings back; they stay until you remove them. The file on the NAS is never changed.</p>
          <div className="btnrow" style={{ flexWrap: "wrap", alignItems: "flex-end" }} onKeyDown={(e) => e.key === "Enter" && find()}>
            <label>From <input type="date" value={date} onChange={(e) => { setDate(e.target.value); if (!to || to < e.target.value) setTo(e.target.value); }} /></label>
            <label>To <input type="date" value={to} min={date} onChange={(e) => setTo(e.target.value)} /></label>
            <label style={{ flex: 1, minWidth: 180 }}>File name <input type="search" value={q} placeholder="Words in any order" onChange={(e) => setQ(e.target.value)} /></label>
            <button disabled={!date || !!busy} onClick={find}>Search</button>
          </div>
          <p className="muted small">One day lists every file. For 2 to 31 days, type part of the file name.</p>
          {busy === "find" && <p className="muted small">Looking on the NAS…</p>}
          {err && <div className="error" role="alert">{err}</div>}
          {files && files.length === 0 && <p className="muted small">No matching files found.</p>}
          {files && total > files.length && <p className="muted small">Showing the newest {files.length} of {total}. Narrow the dates or the name.</p>}
          {files && files.length > 0 && <div className="btnrow">
            <button disabled={!!busy} onClick={() => setPicked(files.map((f) => f.rel_path))}>Select all</button>
            <button disabled={!!busy || !picked.length} onClick={() => setPicked([])}>None</button>
            <button className="primary" disabled={!!busy || !picked.length} onClick={addPicked}>{busy === "add" ? "Adding…" : `Add selected (${picked.length})`}</button>
          </div>}
          {files && files.map((f) => (
            <label key={f.rel_path} className="btnrow" style={{ margin: "4px 0" }}>
              <input type="checkbox" disabled={!!busy} checked={picked.includes(f.rel_path)} onChange={(e) => setPicked((p) => (e.target.checked ? [...p, f.rel_path] : p.filter((x) => x !== f.rel_path)))} />
              <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>{f.filename}</span>
              <span className="muted small">{clock(f.recorded_at)} · {fmtBytes(f.size_bytes)}</span>
            </label>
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
