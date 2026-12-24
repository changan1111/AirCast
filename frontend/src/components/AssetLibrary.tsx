import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Recording } from "../api";
import { draftKey } from "../drafts";

const len = (s: number | null) => (s == null ? "" : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`);

type Marks = { inF: number | null; outF: number | null };
/** Unsaved marks of a recording in this browser tab. The open recording is read from the screen, not from storage. */
const savedMarks = (id: number): Marks => {
  try { const d = JSON.parse(sessionStorage.getItem(draftKey(String(id))) || "null"); return { inF: d?.inF ?? null, outF: d?.outF ?? null }; }
  catch { return { inF: null, outF: null }; }
};
const draftLabel = (m: Marks, fps: number) => {
  if (m.inF === null && m.outF === null) return "";
  return m.inF !== null && m.outF !== null && m.outF >= m.inF && fps ? `Draft ${len((m.outF - m.inF + 1) / fps)}` : "Draft";
};

const status = (r: Recording) => r.state === "UNSTABLE" ? { c: "rec", t: "Recording" }
  : r.proxy_status === "ready" ? { c: "built", t: "Preview built" }
  : r.proxy_status === "processing" ? { c: "building", t: "Building preview" }
  : r.proxy_status === "queued" ? { c: "building", t: "Waiting to build preview" }
  : { c: "wait", t: r.proxy_status === "failed" ? "Ready, preview failed" : "Ready" };
const PEN = <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true"><path d="M4 20l1-4L16 5l3 3L8 19z" /></svg>;

/** Left pane of the editor: completed recordings, newest first. Marks and pieces are kept when switching. */
export default function AssetLibrary({ current, marks }: { current: number; marks: Marks }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Recording[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    const load = () => api<{ items: Recording[] }>("GET", `/api/recordings?state=all&limit=100&q=${encodeURIComponent(q)}`)
      .then((d) => { if (alive) { setItems(d.items.filter((r) => r.state === "COMPLETE" || r.state === "UNSTABLE")); setErr(""); } })
      .catch((e) => { if (alive) setErr(e.message); });
    const t = setTimeout(load, 250), iv = setInterval(load, 10000);
    return () => { alive = false; clearTimeout(t); clearInterval(iv); };
  }, [q]);
  return (
    <aside className="assets" aria-label="Recordings">
      <h3>Recordings</h3>
      <input type="search" aria-label="Search recordings" placeholder="Search recordings" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="legend" aria-label="What the marks mean">
        <span><i className="sdot built" />Preview built</span>
        <span><i className="sdot wait" />Ready</span>
        <span><i className="sdot building" />Building preview</span>
        <span><i className="sdot rec" />Recording</span>
        <span className="pen">{PEN}Draft</span>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      <ul>
        {items?.map((r) => {
          const tag = draftLabel(r.id === current ? marks : savedMarks(r.id), r.fps_num && r.fps_den ? r.fps_num / r.fps_den : 0);
          const s = status(r);
          return (
          <li key={r.id}>
            <Link to={s.c === "rec" ? "/live" : `/rec/${r.id}`} title={s.t} aria-current={r.id === current ? "page" : undefined}>
              {s.c === "built" && <img src={`/api/recordings/${r.id}/thumbnail`} loading="lazy" alt="" />}
              <b><i className={`sdot ${s.c}`} role="img" aria-label={s.t} />{r.filename}</b>
              <span>{new Date(r.recorded_at).toLocaleString()}</span>
              <span>{len(r.duration_s)}</span>
              {tag && <em className="drafttag">{PEN}{tag}</em>}
            </Link>
          </li>
          );
        })}
      </ul>
      {items && !items.length && <p className="muted small">No recordings found.</p>}
    </aside>
  );
}
