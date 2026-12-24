import { useEffect, useState } from "react";
import { api, fmtBytes } from "../api";

interface Item { rel_path: string; filename: string; size_bytes: number; recorded_at: string; id: number | null; state: string | null; proxy_status: string | null }
interface Today { mode: string; day: string; items: Item[] }

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

/** What can still be chosen for this file, and the words for where it stands. */
function where(i: Item): { text: string; tone: string; pickable: boolean } {
  if (i.id === null) return { text: "Not indexed", tone: "muted", pickable: true };
  if (i.state === "UNSTABLE") return { text: "Being checked / still recording", tone: "warn", pickable: i.proxy_status === "none" };
  if (i.state !== "COMPLETE") return { text: i.state === "MISSING" ? "Missing from NAS" : "Not usable yet", tone: "bad", pickable: false };
  if (i.proxy_status === "ready") return { text: "Preview ready", tone: "ok", pickable: false };
  if (i.proxy_status === "queued") return { text: "Preview queued", tone: "warn", pickable: false };
  if (i.proxy_status === "processing") return { text: "Making preview", tone: "warn", pickable: false };
  if (i.proxy_status === "failed") return { text: "Preview failed: choose to retry", tone: "bad", pickable: true };
  return { text: "Indexed, no preview", tone: "muted", pickable: true };
}

/** Manual mode (AIRCAST_INDEX_PROXY_MODE=manual): every file recorded today; tick the ones to index and make a preview for. */
export default function ManualPane({ onChanged }: { onChanged: () => void }) {
  const [d, setD] = useState<Today | null>(null);
  const [pick, setPick] = useState<Set<string>>(new Set());
  const [err, setErr] = useState(""), [msg, setMsg] = useState(""), [busy, setBusy] = useState(false);

  // Closed by default, so the list and cards get the full width; remembered per browser.
  const [open, setOpen] = useState(() => { try { return localStorage.getItem("todayOpen") === "1"; } catch { return false; } });
  const show = (v: boolean) => { setOpen(v); try { localStorage.setItem("todayOpen", v ? "1" : "0"); } catch { /* storage blocked */ } };

  const load = async () => {
    try { setD(await api<Today>("GET", "/api/recordings/manual/today")); setErr(""); }
    catch (e: any) { setErr(e.message || "could not list today's files"); }
  };
  useEffect(() => {
    load();
    const t = window.setInterval(() => { if (!document.hidden) load(); }, 15000);
    return () => window.clearInterval(t);
  }, []);

  const items = d?.items ?? [];
  const pickable = items.filter((i) => where(i).pickable);
  const toggle = (p: string) => setPick((s) => { const n = new Set(s); if (n.has(p)) n.delete(p); else n.add(p); return n; });
  const chosen = [...pick].filter((p) => pickable.some((i) => i.rel_path === p));

  const go = async () => {
    if (!chosen.length) return;
    setBusy(true); setMsg(""); setErr("");
    try {
      const r = await api<{ items: { ok: boolean; error?: string }[]; ok: number }>("POST", "/api/recordings/manual/select", { rel_paths: chosen });
      const bad = r.items.filter((x) => !x.ok);
      setMsg(`${r.ok} file${r.ok === 1 ? "" : "s"} sent for indexing and preview${bad.length ? `; ${bad.length} could not be added (${bad[0].error})` : ""}.`);
      setPick(new Set());
      await load(); onChanged();
    } catch (e: any) { setErr(e.message || "could not send the files"); }
    setBusy(false);
  };

  if (!open) return (
    <button className="pane-fab" onClick={() => show(true)} title={`Today's files (${items.length})`} aria-label={`Show today's files, ${pickable.length} can be chosen`}>
      📂{pickable.length > 0 && <span className="pill">{pickable.length}</span>}
    </button>
  );

  return (
    <aside className="manualpane" aria-label="Today's files">
      <div className="mphead">
        <b>Today&rsquo;s files</b>
        <span className="muted small">{items.length} on the NAS</span>
        <button className="ghost" onClick={() => show(false)} title="Close" aria-label="Close today's files">✕</button>
      </div>
      <div className="muted small" style={{ marginBottom: 8 }}>Manual mode: nothing new is indexed or previewed until you tick it here.</div>
      <div className="mpbar">
        <button className="ghost" disabled={!pickable.length} onClick={() => setPick(new Set(pickable.map((i) => i.rel_path)))}>Select all</button>
        <button className="ghost" disabled={!chosen.length} onClick={() => setPick(new Set())}>None</button>
        <span style={{ flex: 1 }} />
        <button className="primary" disabled={!chosen.length || busy} onClick={go}>{busy ? "Sending\u2026" : `Index & preview (${chosen.length})`}</button>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      {msg && <div className="muted small" role="status" style={{ margin: "6px 0" }}>{msg}</div>}
      <ul className="mplist">
        {items.map((i) => {
          const w = where(i);
          return (
            <li key={i.rel_path} className={w.pickable ? "" : "off"}>
              <label>
                <input type="checkbox" disabled={!w.pickable} checked={pick.has(i.rel_path)} onChange={() => toggle(i.rel_path)} />
                <span className="mpname" title={i.rel_path}>{i.filename}</span>
              </label>
              <div className="mpsub"><span className="mono">{clock(i.recorded_at)}</span><span>{fmtBytes(i.size_bytes)}</span><span className={`badge ${w.tone}`}>{w.text}</span></div>
            </li>
          );
        })}
        {d && !items.length && <li className="muted small">No files recorded today were found on the NAS.</li>}
        {!d && !err && <li className="muted small">Reading the NAS…</li>}
      </ul>
    </aside>
  );
}
