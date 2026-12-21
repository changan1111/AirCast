import { useEffect, useState } from "react";
import { api } from "../api";

interface Now { job: string; rec: string; file: string; kind: string; started: string; running_s: number; pct: number }
interface Done { ts: string; event: string; file?: string; kind?: string; took?: string; frames?: string; method?: string; error?: string }
interface Activity { now: Now[]; recent: Done[]; done_today: number; log_file: string }

const WHAT: Record<string, string> = { DONE: "Done", FAIL: "Failed", CANCEL: "Cancelled", RETRY: "Will retry", DEFER: "Waiting", INTERRUPTED: "Interrupted" };
const TONE: Record<string, string> = { DONE: "ok", FAIL: "bad", CANCEL: "muted", RETRY: "warn", DEFER: "warn", INTERRUPTED: "warn" };
const clock = (iso: string) => { const d = new Date(iso); return isNaN(+d) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }); };
const kindName = (k?: string) => (k === "window" ? "one-minute part" : "full preview");

/** Which previews are being made now and which are done, read from the activity log file (data/logs/proxy_activity.log). */
export default function ProxyActivity() {
  const [a, setA] = useState<Activity | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true, t: number | undefined;
    const load = async () => {
      if (!document.hidden) {
        try { const d = await api<Activity>("GET", "/api/jobs/proxy-activity"); if (alive) { setA(d); setErr(""); } }
        catch (e: any) { if (alive) setErr(e.message || "could not read the activity log"); }
      }
      if (alive) t = window.setTimeout(load, 4000);
    };
    load();
    return () => { alive = false; if (t) window.clearTimeout(t); };
  }, []);

  if (err) return <div className="pxact"><div className="pxhead muted small">Preview activity: {err}</div></div>;
  if (!a) return null;
  const first = a.now[0];
  return (
    <div className="pxact">
      <button className="pxhead" aria-expanded={open} onClick={() => setOpen(!open)} title="Read from the preview activity log">
        <span className={`pxdot${a.now.length ? " busy" : ""}`} aria-hidden="true" />
        <span className="pxline">
          {first ? <>Making preview: <b>{first.file}</b> {first.pct}%{a.now.length > 1 ? ` (+${a.now.length - 1} more)` : ""}</> : "No preview is being made right now"}
        </span>
        <span className="muted small">{a.done_today} done today</span>
        <span className="muted" aria-hidden="true">{open ? "\u25B4" : "\u25BE"}</span>
      </button>
      {open && (
        <div className="pxbody">
          {a.now.map((n) => (
            <div key={n.job} className="pxnow">
              <div className="pxrow"><b>{n.file}</b><span className="muted small">{kindName(n.kind)} · started {clock(n.started)}</span></div>
              <div className="pxbar" role="progressbar" aria-valuenow={n.pct} aria-valuemin={0} aria-valuemax={100}><span style={{ width: `${n.pct}%` }} /></div>
            </div>
          ))}
          {!a.now.length && <div className="muted small">Nothing in progress.</div>}
          <div className="pxhist">
            <div className="muted small" style={{ marginBottom: 4 }}>Recent (newest first)</div>
            {a.recent.length ? a.recent.map((r, i) => (
              <div key={i} className="pxrow small">
                <span className="mono nw">{clock(r.ts)}</span>
                <span className={`badge ${TONE[r.event] || ""}`}>{WHAT[r.event] || r.event}</span>
                <span className="pxfile" title={r.file}>{r.file}</span>
                <span className="muted nw">{kindName(r.kind)}{r.took ? ` \u00b7 ${r.took}` : ""}{r.method ? ` \u00b7 ${r.method}` : ""}</span>
                {r.error && <span className="muted pxerr" title={r.error}>{r.error}</span>}
              </div>
            )) : <div className="muted small">Nothing yet.</div>}
          </div>
          <div className="muted small" style={{ marginTop: 6 }}>Log file: <span className="mono">{a.log_file}</span></div>
        </div>
      )}
    </div>
  );
}
