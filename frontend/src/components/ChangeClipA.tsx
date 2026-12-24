import { useEffect, useState } from "react";
import { api, Recording } from "../api";

/** "Change clip" for Video A: the same search as Video B. */
export default function ChangeClipA({ current, name, onPick }: { current: number; name: string; onPick: (id: number) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState(""), [results, setResults] = useState<Recording[]>([]), [err, setErr] = useState("");
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ state: "COMPLETE", limit: "6", sort: "date", order: "desc" });
      if (q) p.set("q", q);
      api<{ items: Recording[] }>("GET", `/api/recordings?${p}`).then((d) => { setResults(d.items); setErr(""); }).catch((e) => setErr(e.message));
    }, q ? 250 : 0);
    return () => clearTimeout(t);
  }, [q, open]);
  return (<>
    <div className="clabel">Video A · <span className="muted bname" title={name}>{name}</span> <button onClick={() => setOpen(!open)}>{open ? "Cancel" : "Change clip"}</button></div>
    {open && (<>
      <input placeholder="Search your recordings for Video A…" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="stkresults">{results.map((r) => (
        <button key={r.id} className={r.id === current ? "active" : ""} title={r.filename} onClick={() => { setOpen(false); if (r.id !== current) onPick(r.id); }}>{r.filename}</button>))}</div>
      {err && <div className="error">{err}</div>}
    </>)}
  </>);
}
