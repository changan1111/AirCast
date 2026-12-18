import { Fragment, useEffect, useState } from "react";
import { EmptyState, Skel, SkelRows } from "../components/States";
import { Link, useSearchParams } from "react-router-dom";
import { api, ExportRow, FILTER_STATUSES, Lifecycle, LIFECYCLE, hasRole, fmtBytes, fmtDate, PLATFORM_NAME } from "../api";
import { useAuth } from "../auth";
import PageHead from "../components/PageHead";
import ClipCard from "../components/ClipCard";
import RangeChips, { inRange, Range, whenLabel } from "../components/RangeChips";

// Present only inside the optional AirCast desktop shell (Electron). Absent in the ordinary browser.
declare global { interface Window { aircastElectron?: { startDrag: (path: string, iconDataUrl: string) => void } } }

/** What the file itself is doing, shown small under the status while it is being made. */
const WORK: Record<string, string> = { running: "Exporting…", queued: "Waiting in line" };
const platforms = (e: ExportRow) => e.published_platforms.map((p) => PLATFORM_NAME[p] || p).join(", ");
/** Tell the red number in the menu to look again right now. */
const pingAlerts = () => window.dispatchEvent(new Event("aircast-exports-changed"));

async function dragToDesktop(id: number) {
  const { path } = await api<{ path: string; filename: string }>("GET", `/api/exports/${id}/local-path`);
  let icon = "";
  try { const blob = await (await fetch(`/api/exports/${id}/thumbnail`)).blob(); icon = await new Promise((res) => { const fr = new FileReader(); fr.onload = () => res(fr.result as string); fr.readAsDataURL(blob); }); } catch { /* fall back to a generic icon in the shell */ }
  window.aircastElectron!.startDrag(path, icon);
}

function edge(x: any) {
  if (!x) return "not checked";
  if (x.ok === true) return "✔ matches";
  if (x.ok === false) return "✘ MISMATCH";
  return "inconclusive (static picture)";
}

export default function Exports() {
  const { user } = useAuth();
  const [sp, setSp] = useSearchParams();
  const urlStatus = sp.get("status") as Lifecycle | null;
  const status: Lifecycle | "" = urlStatus && urlStatus in LIFECYCLE ? urlStatus : "";
  const setStatus = (s: Lifecycle | "") => { const n = new URLSearchParams(sp); if (s) n.set("status", s); else n.delete("status"); setSp(n, { replace: true }); setPage(0); };
  const [counts, setCounts] = useState<Record<string, number>>({}), [allCount, setAllCount] = useState(0);
  // "Only mine" is remembered for each person on this computer
  const mineKey = `aircast.exportsMine.${user?.id ?? "x"}`;
  const [mine, setMineRaw] = useState(() => { try { const v = localStorage.getItem(mineKey); return v === null ? true : v === "1"; } catch { return true; } });
  const setMine = (v: boolean) => { setMineRaw(v); try { localStorage.setItem(mineKey, v ? "1" : "0"); } catch { /* ignore */ } };
  const [note, setNote] = useState("");
  const [page, setPage] = useState(0);
  const [range, setRange] = useState<Range>("all");
  const [view, setView] = useState<"cards" | "list">(() => (localStorage.getItem("aircast.exportsView") as "cards" | "list") || "cards");
  useEffect(() => { try { localStorage.setItem("aircast.exportsView", view); } catch { /* ignore */ } }, [view]);
  const per = range === "all" ? 25 : 200;           // a date range looks through the 200 newest, so nothing is hidden on a second page
  const [total, setTotal] = useState(0);
  const [rows, setRows] = useState<ExportRow[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [err, setErr] = useState(""), [loaded, setLoaded] = useState(false);

  useEffect(() => {
    const load = () => {
      api<{ total: number; items: ExportRow[] }>("GET", `/api/exports?mine=${mine}&limit=${per}&offset=${page * per}${status ? `&status=${status}` : ""}`).then((d) => { setRows(d.items); setTotal(d.total); setLoaded(true); }).catch((e) => setErr(e.message));
      api<{ total: number; counts: Record<string, number> }>("GET", `/api/exports/status-counts?mine=${mine}`).then((d) => { setCounts(d.counts); setAllCount(d.total); }).catch(() => undefined);
    };
    load();
    const iv = setInterval(load, 3000);
    return () => clearInterval(iv);
  }, [mine, page, per, status]);

  const shown = rows.filter((e) => inRange(e.created_at, range));
  const act = async (id: number, what: "cancel" | "retry") => {
    try { await api("POST", `/api/exports/${id}/${what}`); setErr(""); pingAlerts(); } catch (e: any) { setErr(e.message); }
  };
  const canPublish = hasRole(user, "admin", "approver");
  /** The main button says what the person does next: review a clip waiting for approval, publish an approved one, just view a published one. */
  const openLabel = (e: ExportRow) => (e.lifecycle === "in_review" ? (canPublish ? "Review" : "Open") : e.lifecycle === "approved" ? (canPublish ? "Publish" : "Open") : e.lifecycle === "published" ? "View" : "Open");
  const canDelete = (e: ExportRow) => e.lifecycle === "draft" && e.state === "ready" && (hasRole(user, "admin") || e.created_by === user?.id);
  const deleteDraft = async (e: ExportRow) => {
    if (!window.confirm(`Delete the draft “${e.title || e.name || `Export ${e.id}`}”? The clip and its files are removed for good.`)) return;
    try { await api("DELETE", `/api/exports/${e.id}`); setErr(""); setNote("Draft deleted."); setRows((l) => l.filter((x) => x.id !== e.id)); pingAlerts(); } catch (x: any) { setErr(x.message); }
  };
  const clearDrafts = async () => {
    const all = !mine && hasRole(user, "admin");
    if (!window.confirm(all ? "Delete ALL finished draft clips of ALL users? This cannot be undone. Clips still being made are kept." : "Delete all your finished draft clips? This cannot be undone. Clips still being made are kept.")) return;
    try {
      const r = await api<{ deleted: number; skipped: number }>("POST", "/api/exports/drafts/clear", { mine: !all });
      setErr(""); setNote(`${r.deleted} draft${r.deleted === 1 ? "" : "s"} deleted.`);
      setRows((l) => l.filter((x) => !(x.lifecycle === "draft" && x.state === "ready" && (all || x.created_by === user?.id))));
    } catch (x: any) { setErr(x.message); }
  };
  const abortScheduled = async (e: ExportRow) => {
    if (!window.confirm(`Abort the ${e.scheduled_count} scheduled post${e.scheduled_count === 1 ? "" : "s"} of this clip? Nothing will be posted.`)) return;
    try { await api("POST", `/api/exports/${e.id}/publications/abort-scheduled`); setErr(""); } catch (x: any) { setErr(x.message); }
  };
  const dismiss = async (id: number) => {
    try { await api("POST", `/api/exports/${id}/ack`); setErr(""); setRows((l) => l.map((x) => (x.id === id ? { ...x, needs_alert: false } : x))); pingAlerts(); } catch (e: any) { setErr(e.message); }
  };

  /** The line under a card or a status: what is being done, what went out, what is scheduled, and what the editor should look at. */
  const extra = (e: ExportRow) => (
    <>
      {WORK[e.state] && <div className="muted small">{WORK[e.state]}{e.state === "running" && e.progress ? ` ${Math.round(e.progress * 100)}%` : ""}</div>}
      {e.published_count > 0 && <div className="small okline">Published to {platforms(e)}</div>}
      {e.scheduled_count > 0 && e.next_scheduled_at && <div className="small">Scheduled · next {fmtDate(e.next_scheduled_at)}</div>}
      {e.needs_alert && (hasRole(user, "admin") || e.created_by === user?.id) && (
        <div className="alertline"><span>{e.lifecycle === "failed" ? "The export failed." : "Sent back by the approver."}</span><button onClick={() => dismiss(e.id)}>Dismiss</button></div>
      )}
    </>
  );
  const cardActions = (e: ExportRow) => {
    const can = hasRole(user, "admin") || e.created_by === user?.id;
    return (
      <>
        {e.state === "ready" && <Link className="btn primary" to={`/exports/${e.id}`}>{openLabel(e)}</Link>}
        {e.state === "ready" && <a className="btn" href={`/api/exports/${e.id}/download`}>Download</a>}
        {(e.state === "queued" || e.state === "running") && can && <button onClick={() => act(e.id, "cancel")}>Cancel</button>}
        {e.scheduled_count > 0 && canPublish && <button className="danger" onClick={() => abortScheduled(e)}>Abort scheduled</button>}
        {canDelete(e) && <button className="danger" onClick={() => deleteDraft(e)}>Delete</button>}
        {(e.state === "failed" || e.state === "cancelled") && can && <button onClick={() => act(e.id, "retry")}>Retry</button>}
        {e.state === "ready" && window.aircastElectron && <button title="Drag this into Final Cut Pro or Finder" draggable onDragStart={(ev) => { ev.preventDefault(); dragToDesktop(e.id); }}>⠿ FCP</button>}
      </>
    );
  };

  return (
    <div>
      <PageHead title="Exports" sub="Track, review and download your finished clips." />
      <div className="fchips statusbar" role="group" aria-label="Status">
        <button className={`fchip${status === "" ? " on" : ""}`} aria-pressed={status === ""} onClick={() => setStatus("")}>All <span className="fcount">{allCount}</span></button>
        {FILTER_STATUSES.map((k) => <button key={k} className={`fchip${status === k ? " on" : ""}`} aria-pressed={status === k} onClick={() => setStatus(k)}>{LIFECYCLE[k].short} <span className="fcount">{counts[k] ?? 0}</span></button>)}
      </div>
      <div className="filters">
        <RangeChips value={range} onChange={(r) => { setRange(r); setPage(0); }} />
        <label><input type="checkbox" checked={mine} onChange={(e) => { setMine(e.target.checked); setPage(0); }} /> Only mine</label>
        <div className="seg">
          <button className={view === "cards" ? "active" : ""} aria-pressed={view === "cards"} onClick={() => setView("cards")}>Cards</button>
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
        </div>
        <span className="muted small">Updates every 3 s. Exports are kept for a limited time; download what you need.</span>
      </div>
      {status === "draft" && (counts.draft ?? 0) > 0 && <div style={{ margin: "8px 0" }}><button className="danger" onClick={clearDrafts}>Delete all drafts{!mine && hasRole(user, "admin") ? " (everyone's)" : ""}</button></div>}
      {note && <div className="okline small" role="status" style={{ margin: "6px 0" }}>{note}</div>}
      {err && <div className="error" role="alert">{err}</div>}
      {rows.length > 0 && rows[0].lifecycle === undefined && <div className="error" role="alert">The AirCast server is older than this screen. Stop AirCast, copy the new backend files, run <code>python -m app.cli migrate</code>, then start it again.</div>}
      {view === "cards" && (
        <div className="thumbgrid">
          {shown.map((e) => {
            const L = LIFECYCLE[e.lifecycle] ?? LIFECYCLE.draft;
            return <ClipCard key={e.id} e={e} badge={L.label} tone={L.tone} when={whenLabel(e.created_at)} progress={e.state === "running" || e.state === "queued" ? e.progress || 0 : null}
              note={<>{e.error && <div className="muted small" title={e.error}>{e.error.slice(0, 90)}</div>}<div className="muted small">By {e.created_by_name}</div>{extra(e)}</>} actions={cardActions(e)} />;
          })}
          {!loaded && !err && Array.from({ length: 4 }, (_, i) => <div key={i} className="thumbcard" aria-hidden="true"><Skel h={150} r={0} /><div className="thumbmeta"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}
        </div>
      )}
      {view === "cards" && loaded && !shown.length && <EmptyState icon="exports" title={status ? `Nothing is “${LIFECYCLE[status].short}”` : range === "all" ? "No exports yet" : "No exports in this time range"} hint={status ? "Choose another status above, or All." : range === "all" ? "Open a recording, mark In and Out, and press Export." : "Choose All to see every export."} action={<Link className="btn" to="/recordings">Go to Recordings</Link>} />}
      {view === "list" && <div className="tablewrap"><table className="grid">
        <thead><tr><th scope="col">#</th><th scope="col">Name</th><th scope="col">Format</th><th scope="col">Range (timecode)</th><th scope="col">Length</th><th scope="col">By</th><th scope="col">Created</th><th scope="col">Status</th><th scope="col"></th></tr></thead>
        <tbody>
          {shown.map((e) => (
            <Fragment key={e.id}>
              <tr>
                <td>{e.id}</td>
                <td>{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}<Link to={`/exports/${e.id}`}>{e.title || e.name || `Export ${e.id}`}</Link>
                  {e.state === "ready" && (e.review_state === "approved" || e.review_state === "rejected") && <div className={`reasonline ${e.review_state === "rejected" ? "bad" : "ok"}`}>{e.review_state === "rejected" ? "Rejected" : "Approved"} by {e.reviewed_by_name}{e.review_note ? <> — “{e.review_note}”</> : null}</div>}</td>
                <td>{e.stack ? (e.stack.layout === "side" ? `16:9 news (${e.stack.clip_b ? "2 clips" : "1 clip"} + text pane)` : "9:16 stacked (2 clips + text)") : e.preset === "landscape" ? "16:9 landscape" : `9:16 vertical (crop ${Math.round(e.crop_pos * 100)}%)`}{e.branding_template_name ? <div className="muted small">branding: {e.branding_template_name}</div> : null}</td>
                <td className="mono">{e.provisional && <div><span className="badge warn">provisional</span>{e.superseded_by ? <span className="muted small"> final-quality version: <Link to={`/exports/${e.superseded_by}`}>#{e.superseded_by}</Link></span> : <span className="muted small"> final version follows when the recording ends</span>}</div>}{e.pieces && e.pieces.length > 1 ? `${e.pieces.length} pieces joined, ${e.n_frames} frames` : e.in_tc ? `${e.in_tc} → ${e.out_tc}` : `${e.n_frames} frames`}</td>
                <td>{e.duration_s.toFixed(2)} s</td>
                <td>{e.created_by_name}</td>
                <td>{fmtDate(e.created_at)}</td>
                <td>
                  <span className={`badge ${(LIFECYCLE[e.lifecycle] ?? LIFECYCLE.draft).tone}`}>{(LIFECYCLE[e.lifecycle] ?? LIFECYCLE.draft).label}</span>
                  {extra(e)}
                  {(e.state === "running" || e.state === "queued") && <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((e.progress || 0) * 100)}><div style={{ width: `${Math.round((e.progress || 0) * 100)}%` }} /></div>}
                  {e.error && <div className="muted small" title={e.error}>{e.error.slice(0, 80)}</div>}
                </td>
                <td className="actions">
                  {e.state === "ready" && <><Link className="btn" to={`/exports/${e.id}`}>{openLabel(e)}</Link> <button onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? "Hide" : "Quick view"}</button> <a className="btn" href={`/api/exports/${e.id}/download`}>Download {e.output_size ? fmtBytes(e.output_size) : ""}</a>
                    {window.aircastElectron && <button title="Drag this into Final Cut Pro or Finder" draggable onDragStart={(ev) => { ev.preventDefault(); dragToDesktop(e.id); }}>⠿ Drag to FCP</button>}</>}
                  {(e.state === "queued" || e.state === "running") && (hasRole(user, "admin") || e.created_by === user?.id) && <button onClick={() => act(e.id, "cancel")}>Cancel</button>}
                  {e.scheduled_count > 0 && canPublish && <button className="danger" onClick={() => abortScheduled(e)}>Abort scheduled</button>}
                  {canDelete(e) && <button className="danger" onClick={() => deleteDraft(e)}>Delete</button>}
                  {(e.state === "failed" || e.state === "cancelled") && (hasRole(user, "admin") || e.created_by === user?.id) && <button onClick={() => act(e.id, "retry")}>Retry</button>}
                </td>
              </tr>
              {open === e.id && e.state === "ready" && (
                <tr><td colSpan={9}>
                  <div className="preview">
                    <video controls src={`/api/exports/${e.id}/media`} style={{ maxHeight: 420, maxWidth: "100%" }} />
                    <div className="checks">
                      <b>Automatic checks</b>
                      <div>Frames: {e.validation?.checks?.frames} (expected {e.n_frames}) · Size {e.validation?.checks?.size} · A/V difference {e.validation?.checks?.av_diff_ms ?? "n/a"} ms</div>
                      <div>First frame vs source: {edge(e.validation?.edges?.first)} · Last frame vs source: {edge(e.validation?.edges?.last)}</div>
                      <div className="muted small">Always play the clip yourself before publishing: check sound, picture and crop.</div>
                    </div>
                  </div>
                </td></tr>
              )}
            </Fragment>
          ))}
          {!loaded && !err && <SkelRows rows={6} cols={9} />}
          {loaded && !shown.length && <tr><td colSpan={9}><EmptyState icon="exports" title={status ? `Nothing is “${LIFECYCLE[status].short}”` : range === "all" ? "No exports yet" : "No exports in this time range"} hint={status ? "Choose another status above, or All." : range === "all" ? "Open a recording, mark In and Out, and press Export." : "Choose All to see every export."} action={<Link className="btn" to="/recordings">Go to Recordings</Link>} /></td></tr>}
        </tbody>
      </table></div>}
      {range === "all" && <div className="pager">
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
        <span className="muted">{total ? `${page * per + 1}–${Math.min((page + 1) * per, total)} of ${total}` : "0"}</span>
        <button disabled={(page + 1) * per >= total} onClick={() => setPage(page + 1)}>Next ›</button>
      </div>}
    </div>
  );
}
