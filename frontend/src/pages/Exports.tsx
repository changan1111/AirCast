import { Fragment, useEffect, useState } from "react";
import { EmptyState, Skel, SkelRows } from "../components/States";
import { Link } from "react-router-dom";
import { api, ExportRow, hasRole, fmtBytes, fmtDate } from "../api";
import { useAuth } from "../auth";
import PageHead from "../components/PageHead";
import ClipCard from "../components/ClipCard";
import RangeChips, { inRange, Range, whenLabel } from "../components/RangeChips";

// Present only inside the optional AirCast desktop shell (Electron). Absent in the ordinary browser.
declare global { interface Window { aircastElectron?: { startDrag: (path: string, iconDataUrl: string) => void } } }

const STATE_LABEL: Record<string, string> = { ready: "Ready", running: "Exporting…", queued: "Waiting in line", failed: "Failed", cancelled: "Cancelled", expired: "Expired" };
const BADGE: Record<string, string> = { ready: "ok", running: "warn", queued: "warn", failed: "bad", cancelled: "muted", expired: "muted" };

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
  const [mine, setMine] = useState(true);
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
    const load = () => api<{ total: number; items: ExportRow[] }>("GET", `/api/exports?mine=${mine}&limit=${per}&offset=${page * per}`).then((d) => { setRows(d.items); setTotal(d.total); setLoaded(true); }).catch((e) => setErr(e.message));
    load();
    const iv = setInterval(load, 3000);
    return () => clearInterval(iv);
  }, [mine, page, per]);

  const shown = rows.filter((e) => inRange(e.created_at, range));
  const act = async (id: number, what: "cancel" | "retry") => {
    try { await api("POST", `/api/exports/${id}/${what}`); setErr(""); } catch (e: any) { setErr(e.message); }
  };

  const cardBadge = (e: ExportRow): [string, "ok" | "warn" | "bad" | "muted"] =>
    e.state !== "ready" ? [STATE_LABEL[e.state] || e.state, BADGE[e.state] as any]
      : e.review_state === "approved" ? ["Approved", "ok"] : e.review_state === "rejected" ? ["Rejected", "bad"] : e.review_state === "submitted" ? ["In review", "warn"] : ["Draft", "muted"];
  const cardActions = (e: ExportRow) => {
    const can = hasRole(user, "admin") || e.created_by === user?.id;
    return (
      <>
        {e.state === "ready" && <Link className="btn primary" to={`/exports/${e.id}`}>{e.review_state === "draft" || e.review_state === "rejected" ? "Open" : "Review"}</Link>}
        {e.state === "ready" && <a className="btn" href={`/api/exports/${e.id}/download`}>Download</a>}
        {(e.state === "queued" || e.state === "running") && can && <button onClick={() => act(e.id, "cancel")}>Cancel</button>}
        {(e.state === "failed" || e.state === "cancelled") && can && <button onClick={() => act(e.id, "retry")}>Retry</button>}
        {e.state === "ready" && window.aircastElectron && <button title="Drag this into Final Cut Pro or Finder" draggable onDragStart={(ev) => { ev.preventDefault(); dragToDesktop(e.id); }}>⠿ FCP</button>}
      </>
    );
  };

  return (
    <div>
      <PageHead title="Exports" sub="Track, review and download your finished clips." />
      <div className="filters">
        <RangeChips value={range} onChange={(r) => { setRange(r); setPage(0); }} />
        <label><input type="checkbox" checked={mine} onChange={(e) => { setMine(e.target.checked); setPage(0); }} /> Only mine</label>
        <div className="seg">
          <button className={view === "cards" ? "active" : ""} aria-pressed={view === "cards"} onClick={() => setView("cards")}>Cards</button>
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
        </div>
        <span className="muted small">Updates every 3 s. Exports are kept for a limited time; download what you need.</span>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      {view === "cards" && (
        <div className="thumbgrid">
          {shown.map((e) => {
            const [badge, tone] = cardBadge(e);
            return <ClipCard key={e.id} e={e} badge={badge} tone={tone} when={whenLabel(e.created_at)} progress={e.state === "running" || e.state === "queued" ? e.progress || 0 : null}
              note={<>{e.error && <div className="muted small" title={e.error}>{e.error.slice(0, 90)}</div>}<div className="muted small">By {e.created_by_name}</div></>} actions={cardActions(e)} />;
          })}
          {!loaded && !err && Array.from({ length: 4 }, (_, i) => <div key={i} className="thumbcard" aria-hidden="true"><Skel h={150} r={0} /><div className="thumbmeta"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}
        </div>
      )}
      {view === "cards" && loaded && !shown.length && <EmptyState icon="exports" title={range === "all" ? "No exports yet" : "No exports in this time range"} hint={range === "all" ? "Open a recording, mark In and Out, and press Export." : "Choose All to see every export."} action={<Link className="btn" to="/">Go to Recordings</Link>} />}
      {view === "list" && <div className="tablewrap"><table className="grid">
        <thead><tr><th scope="col">#</th><th scope="col">Name</th><th scope="col">Format</th><th scope="col">Range (timecode)</th><th scope="col">Length</th><th scope="col">By</th><th scope="col">Created</th><th scope="col">Status</th><th scope="col"></th></tr></thead>
        <tbody>
          {shown.map((e) => (
            <Fragment key={e.id}>
              <tr>
                <td>{e.id}</td>
                <td>{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}<Link to={`/exports/${e.id}`}>{e.title || e.name || `Export ${e.id}`}</Link>
                  {e.state === "ready" && <div><span className={`badge ${e.review_state === "approved" ? "ok" : e.review_state === "rejected" ? "bad" : e.review_state === "submitted" ? "warn" : "muted"}`}>{e.review_state === "draft" ? "draft" : e.review_state}</span></div>}
                  {e.state === "ready" && (e.review_state === "approved" || e.review_state === "rejected") && <div className={`reasonline ${e.review_state === "rejected" ? "bad" : "ok"}`}>{e.review_state === "rejected" ? "Rejected" : "Approved"} by {e.reviewed_by_name}{e.review_note ? <> — “{e.review_note}”</> : null}</div>}</td>
                <td>{e.stack ? (e.stack.layout === "side" ? `16:9 news (${e.stack.clip_b ? "2 clips" : "1 clip"} + text pane)` : "9:16 stacked (2 clips + text)") : e.preset === "landscape" ? "16:9 landscape" : `9:16 vertical (crop ${Math.round(e.crop_pos * 100)}%)`}{e.branding_template_name ? <div className="muted small">branding: {e.branding_template_name}</div> : null}</td>
                <td className="mono">{e.provisional && <div><span className="badge warn">provisional</span>{e.superseded_by ? <span className="muted small"> final-quality version: <Link to={`/exports/${e.superseded_by}`}>#{e.superseded_by}</Link></span> : <span className="muted small"> final version follows when the recording ends</span>}</div>}{e.pieces && e.pieces.length > 1 ? `${e.pieces.length} pieces joined, ${e.n_frames} frames` : e.in_tc ? `${e.in_tc} → ${e.out_tc}` : `${e.n_frames} frames`}</td>
                <td>{e.duration_s.toFixed(2)} s</td>
                <td>{e.created_by_name}</td>
                <td>{fmtDate(e.created_at)}</td>
                <td>
                  <span className={`badge ${BADGE[e.state]}`}>{STATE_LABEL[e.state] || e.state}</span>
                  {(e.state === "running" || e.state === "queued") && <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((e.progress || 0) * 100)}><div style={{ width: `${Math.round((e.progress || 0) * 100)}%` }} /></div>}
                  {e.error && <div className="muted small" title={e.error}>{e.error.slice(0, 80)}</div>}
                </td>
                <td className="actions">
                  {e.state === "ready" && <><Link className="btn" to={`/exports/${e.id}`}>Review</Link> <button onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? "Hide" : "Quick view"}</button> <a className="btn" href={`/api/exports/${e.id}/download`}>Download {e.output_size ? fmtBytes(e.output_size) : ""}</a>
                    {window.aircastElectron && <button title="Drag this into Final Cut Pro or Finder" draggable onDragStart={(ev) => { ev.preventDefault(); dragToDesktop(e.id); }}>⠿ Drag to FCP</button>}</>}
                  {(e.state === "queued" || e.state === "running") && (hasRole(user, "admin") || e.created_by === user?.id) && <button onClick={() => act(e.id, "cancel")}>Cancel</button>}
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
          {loaded && !shown.length && <tr><td colSpan={9}><EmptyState icon="exports" title={range === "all" ? "No exports yet" : "No exports in this time range"} hint={range === "all" ? "Open a recording, mark In and Out, and press Export." : "Choose All to see every export."} action={<Link className="btn" to="/">Go to Recordings</Link>} /></td></tr>}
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
