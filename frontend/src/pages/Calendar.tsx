import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, fmtDate, fmtNum, hasRole, PLATFORM_NAME, toLocalInput } from "../api";
import { useAuth } from "../auth";
import { useDialog, useToast } from "../components/Feedback";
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
  const { user } = useAuth();
  const toast = useToast();
  const dlg = useDialog();
  const canMove = hasRole(user, "admin", "approver");          // the same people who can publish can reschedule
  const [dragId, setDragId] = useState<number | null>(null), [over, setOver] = useState<string | null>(null);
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
  const MIN_LEAD_MS = 60e3;                                           // the server wants a little lead time too and says so if it is not enough
  const send = async (i: Item, when: Date) => {
    const before = items;
    setItems((l) => l.map((x) => (x.id === i.id ? { ...x, scheduled_at: when.toISOString(), when_at: when.toISOString() } : x)));     // move it on screen at once
    try {
      await api("POST", `/api/publications/${i.id}/reschedule`, { scheduled_at: when.toISOString() });
      toast.ok(`Moved to ${fmtDate(when.toISOString())}.`);
    } catch (e) { setItems(before); toast.bad((e as ApiError).message); }
    load();
  };
  /** Dropped on another day: the time box opens with the same time of day already filled in. Press Move to keep it, or change it first. */
  const moveToDay = async (i: Item, day: Date) => {
    const was = new Date(i.when_at);
    if (dayKey(was) === dayKey(day)) return;
    let guess = new Date(day.getFullYear(), day.getMonth(), day.getDate(), was.getHours(), was.getMinutes());
    if (guess.getTime() < Date.now() + MIN_LEAD_MS) { guess = new Date(Date.now() + 3600e3); guess.setMinutes(0, 0, 0); }
    const v = await dlg.prompt({ title: "Move to another day", body: `${day.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}. Change the time if you need to.`, label: "Date and time (your computer's time)", type: "datetime-local", initial: toLocalInput(guess), confirmText: "Move", required: true });
    if (!v) return;
    const when = new Date(v);
    if (isNaN(when.getTime())) { toast.bad("That date and time was not understood."); return; }
    await send(i, when);
  };
  const moveWithDialog = async (i: Item) => {
    const v = await dlg.prompt({ title: "Move this post", label: "New date and time (your computer's time)", type: "datetime-local", initial: toLocalInput(new Date(i.when_at)), confirmText: "Move", required: true });
    if (!v) return;
    const d = new Date(v);
    if (isNaN(d.getTime())) { toast.bad("That date and time was not understood."); return; }
    await send(i, d);
  };
  const abort = async (i: Item) => {
    if (!(await dlg.confirm({ title: "Abort this scheduled post?", body: `“${i.title}” will NOT be posted to ${PLATFORM_NAME[i.platform]} at ${fmtDate(i.when_at)}.`, confirmText: "Abort post", cancelText: "Keep it", tone: "danger" }))) return;
    try { await api("POST", `/api/publications/${i.id}/cancel`); toast.ok("Scheduled post aborted."); } catch (e) { toast.bad((e as ApiError).message); }
    load();
  };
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
        {canMove && <span className="muted small">Drag a scheduled post to another day, then set the time. Or use Move… to change the date and time.</span>}
        <span className="muted small">
          <span className="chip scheduled" style={{ display: "inline-block" }}>scheduled</span> <span className="chip published" style={{ display: "inline-block" }}>published</span> <span className="chip bad" style={{ display: "inline-block" }}>needs attention</span>
        </span>
      </div>
      <div className="cal">
        {DOW.map((d) => <div key={d} className="dow">{d}</div>)}
        {days.map((d) => {
          const k = dayKey(d), list = byDay[k] || [];
          return (
            <div key={k} className={`day${over === k ? " dropping" : ""}${d.getMonth() !== month.getMonth() ? " other" : ""}${k === today ? " today" : ""}${k === sel ? " sel" : ""}`} role="button" tabIndex={0} aria-pressed={k === sel} aria-label={`${d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}, ${list.length ? `${list.length} post${list.length > 1 ? "s" : ""}` : "nothing planned"}`} onClick={() => setSel(k)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel(k); } }}
              onDragOver={(e) => { if (dragId != null) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (over !== k) setOver(k); } }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver((o) => (o === k ? null : o)); }}
              onDrop={(e) => { e.preventDefault(); const i = items.find((x) => x.id === dragId); setOver(null); setDragId(null); if (i) { setSel(k); void moveToDay(i, d); } }}>
              <span className="dn">{d.getDate()}</span>
              {list.slice(0, 3).map((i) => <span key={i.id} className={`chip ${chipClass(i)}${canMove && i.scheduled ? " movable" : ""}${dragId === i.id ? " dragging" : ""}`}
                draggable={canMove && i.scheduled} onDragStart={(e) => { setDragId(i.id); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i.id)); }} onDragEnd={() => { setDragId(null); setOver(null); }}
                title={`${i.title} · ${PLATFORM_NAME[i.platform]} · ${i.account_label}${canMove && i.scheduled ? " · drag to another day to reschedule" : ""}`}>{hhmm(i.when_at)} {SHORT[i.platform]} {i.title}</span>)}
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
                    {canMove && i.scheduled && <div><button className="small" onClick={() => moveWithDialog(i)}>Move…</button> <button className="small danger" onClick={() => abort(i)}>Abort</button></div>}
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
              <div><Link to={`/exports/${i.export_id}`}>{i.title}</Link> <span className="muted small">{i.account_label}</span>{canMove && <> <button className="small danger" onClick={() => abort(i)}>Abort</button></>}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
