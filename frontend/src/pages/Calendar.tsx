import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate, fmtNum, PLATFORM_NAME } from "../api";
import PageHead from "../components/PageHead";

interface Item {
  id: number; export_id: number; platform: string; state: string; mode: string; external_url: string | null; last_error: string | null; error_class: string | null;
  scheduled_at: string | null; account_label: string; requested_by_name: string | null; title: string; views: number | null; scheduled: boolean; when_at: string;
}

const SHORT: Record<string, string> = { youtube: "YT", facebook: "FB", instagram: "IG", x: "X" };
const STATE: Record<string, string> = { published: "Published", dry_run_done: "Dry run", queued: "Queued", running: "Publishing…", waiting: "Waiting", failed: "Failed", cancelled: "Cancelled", needs_attention: "Needs a person" };
const p2 = (n: number) => String(n).padStart(2, "0");
const dayKey = (d: Date) => `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const chipClass = (i: Item) => (i.scheduled ? "scheduled" : i.state === "published" ? "published" : ["failed", "needs_attention"].includes(i.state) ? "bad" : ["waiting", "running", "queued"].includes(i.state) ? "warn" : "muted");
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function Calendar() {
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [platform, setPlatform] = useState("");
  const [items, setItems] = useState<Item[]>([]);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(() => dayKey(new Date()));
  const gridStart = useMemo(() => new Date(month.getFullYear(), month.getMonth(), 1 - ((month.getDay() + 6) % 7)), [month]);   // weeks start on Monday
  const days = useMemo(() => Array.from({ length: 42 }, (_, i) => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i)), [gridStart]);

  const load = useCallback(() => {
    const end = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + 42);
    const q = `start=${encodeURIComponent(gridStart.toISOString())}&end=${encodeURIComponent(end.toISOString())}${platform ? `&platform=${platform}` : ""}`;
    api<{ items: Item[] }>("GET", `/api/publishing/calendar?${q}`).then((d) => { setItems(d.items); setErr(""); }).catch((e) => setErr(e.message));
  }, [gridStart, platform]);
  useEffect(() => { load(); const iv = setInterval(load, 30000); return () => clearInterval(iv); }, [load]);

  const byDay = useMemo(() => {
    const m: Record<string, Item[]> = {};
    for (const i of items) (m[dayKey(new Date(i.when_at))] ||= []).push(i);
    return m;
  }, [items]);
  const today = dayKey(new Date());
  const shift = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const upcoming = items.filter((i) => i.scheduled).slice(0, 8);
  const chosen = byDay[sel] || [];

  return (
    <div>
      <PageHead title="Calendar" sub="What was posted, and what is waiting for its time. Times are shown in your computer's time zone.">
        <select aria-label="Platform" value={platform} onChange={(e) => setPlatform(e.target.value)} style={{ width: "auto" }}>
          <option value="">All platforms</option>
          {Object.entries(PLATFORM_NAME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </PageHead>
      {err && <div className="error" role="alert">{err}</div>}
      <div className="btnrow">
        <button onClick={() => shift(-1)} aria-label="Previous month">‹ Previous</button>
        <b aria-live="polite" style={{ minWidth: 150, textAlign: "center" }}>{month.toLocaleDateString([], { month: "long", year: "numeric" })}</b>
        <button onClick={() => shift(1)} aria-label="Next month">Next ›</button>
        <button onClick={() => { const d = new Date(); setMonth(new Date(d.getFullYear(), d.getMonth(), 1)); setSel(dayKey(d)); }}>Today</button>
        <span className="muted small">
          <span className="chip scheduled" style={{ display: "inline-block" }}>scheduled</span> <span className="chip published" style={{ display: "inline-block" }}>published</span> <span className="chip bad" style={{ display: "inline-block" }}>needs attention</span>
        </span>
      </div>
      <div className="cal">
        {DOW.map((d) => <div key={d} className="dow">{d}</div>)}
        {days.map((d) => {
          const k = dayKey(d), list = byDay[k] || [];
          return (
            <div key={k} className={`day${d.getMonth() !== month.getMonth() ? " other" : ""}${k === today ? " today" : ""}${k === sel ? " sel" : ""}`} role="button" tabIndex={0} aria-pressed={k === sel} aria-label={`${d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}, ${list.length ? `${list.length} post${list.length > 1 ? "s" : ""}` : "nothing planned"}`} onClick={() => setSel(k)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel(k); } }}>
              <span className="dn">{d.getDate()}</span>
              {list.slice(0, 3).map((i) => <span key={i.id} className={`chip ${chipClass(i)}`} title={`${i.title} · ${PLATFORM_NAME[i.platform]} · ${i.account_label}`}>{hhmm(i.when_at)} {SHORT[i.platform]} {i.title}</span>)}
              {list.length > 3 && <span className="muted small">+{list.length - 3} more</span>}
            </div>
          );
        })}
      </div>

      <div className="two" style={{ marginTop: 16 }}>
        <div className="panel">
          <h3>{new Date(sel + "T00:00:00").toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}</h3>
          {!chosen.length && <div className="muted">Nothing on this day.</div>}
          {chosen.length > 0 && (
            <table className="grid"><thead><tr><th scope="col">Time</th><th scope="col">Where</th><th scope="col">Clip</th><th scope="col">Status</th></tr></thead><tbody>
              {chosen.map((i) => (
                <tr key={i.id}>
                  <td className="nw">{hhmm(i.when_at)}</td>
                  <td>{PLATFORM_NAME[i.platform]}<div className="muted small">{i.account_label}{i.mode === "dry_run" ? " · dry run" : ""}</div></td>
                  <td><Link to={`/exports/${i.export_id}`}>{i.title}</Link>{i.requested_by_name && <div className="muted small">by {i.requested_by_name}</div>}</td>
                  <td><span className={`badge ${i.scheduled ? "info" : i.state === "published" ? "ok" : ["failed", "needs_attention"].includes(i.state) ? "bad" : "muted"}`}>{i.scheduled ? "Scheduled" : STATE[i.state]}</span>
                    {i.state === "published" && i.views != null && <div className="muted small">👁 {fmtNum(i.views)}</div>}
                    {i.external_url && <div className="small"><a href={i.external_url} target="_blank" rel="noreferrer">open post</a></div>}
                    {["failed", "needs_attention"].includes(i.state) && i.last_error && <div className="err small">{i.last_error}</div>}</td>
                </tr>
              ))}
            </tbody></table>
          )}
        </div>
        <div className="panel">
          <h3>Coming up</h3>
          {!upcoming.length && <div className="muted">Nothing is scheduled in this view. Schedule a post from an approved export.</div>}
          {upcoming.map((i) => (
            <div key={i.id} style={{ margin: "8px 0" }}>
              <b>{fmtDate(i.when_at)}</b> · {PLATFORM_NAME[i.platform]}
              <div><Link to={`/exports/${i.export_id}`}>{i.title}</Link> <span className="muted small">{i.account_label}</span></div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
