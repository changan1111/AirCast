import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { EmptyState, Skel } from "../components/States";
import { api, ExportRow, fmtDur } from "../api";
import PageHead from "../components/PageHead";
import RangeChips, { inRange, Range, whenLabel } from "../components/RangeChips";
import { fmtOf, PublishModal, ReviewModal } from "../components/ClipModal";

type RS = "submitted" | "approved" | "rejected";
const TABS: [RS, string][] = [["submitted", "Waiting for approval"], ["approved", "Approved"], ["rejected", "Rejected"]];
const tint = (id: number) => { const h = (id * 47) % 360; return `linear-gradient(135deg, hsl(${h} 52% 30%), hsl(${(h + 28) % 360} 58% 13%))`; };
/** The moment that matters for this tab: when it was sent, or when it was decided. */
const stamp = (e: ExportRow, s: RS) => (s === "submitted" ? e.submitted_at : e.reviewed_at || e.submitted_at);

/** The reason or note an approver left, shown right on the card or row. */
function Reason({ e }: { e: ExportRow }) {
  if (e.review_state !== "approved" && e.review_state !== "rejected") return null;
  const bad = e.review_state === "rejected";
  return (
    <div className={`creason ${bad ? "bad" : "ok"}`}>
      <b>{bad ? "Rejected" : "Approved"} by {e.reviewed_by_name || "-"}</b>
      {e.review_note ? <span>“{e.review_note}”</span> : <span className="muted">{bad ? "No reason given" : "No note"}</span>}
    </div>
  );
}

export default function Review() {
  const [tab, setTab] = useState<RS>("submitted");
  const [range, setRange] = useState<Range>("all");
  const [view, setView] = useState<"cards" | "list">(() => (localStorage.getItem("aircast.reviewView") as "cards" | "list") || "cards");
  const [data, setData] = useState<Record<RS, ExportRow[]>>({ submitted: [], approved: [], rejected: [] });
  const [err, setErr] = useState(""), [loaded, setLoaded] = useState(false);
  const [rev, setRev] = useState<ExportRow | null>(null), [pub, setPub] = useState<ExportRow | null>(null);
  useEffect(() => { try { localStorage.setItem("aircast.reviewView", view); } catch { /* ignore */ } }, [view]);

  const load = useCallback(() => {
    Promise.all(TABS.map(([s]) => api<{ items: ExportRow[] }>("GET", `/api/review?state=${s}&limit=200`).then((d) => [s, d.items] as const)))
      .then((r) => { setData(Object.fromEntries(r) as Record<RS, ExportRow[]>); setErr(""); setLoaded(true); })
      .catch((e) => setErr(e.message));
  }, []);
  useEffect(() => { load(); const iv = setInterval(load, 5000); return () => clearInterval(iv); }, [load]);

  const rows = data[tab].filter((e) => inRange(stamp(e, tab), range));
  const title = (e: ExportRow) => e.title || e.name || `Export ${e.id}`;
  const thumb = (e: ExportRow) => e.has_thumbnail ? <img src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} loading="lazy" alt="" /> : null;
  const actions = (e: ExportRow, wide?: boolean) => (
    <div className={`cact${wide ? "" : " inline"}`}>
      {tab === "submitted" && <button className="primary" onClick={() => setRev(e)}>Review</button>}
      {tab === "approved" && <button className="primary" onClick={() => setPub(e)}>Publish</button>}
      <Link className="btn" to={`/exports/${e.id}`}>{tab === "rejected" ? "Open" : "Details"}</Link>
    </div>
  );
  const emptyTitle = range !== "all" ? "Nothing in this time range" : tab === "submitted" ? "Nothing is waiting for approval" : "Nothing here";
  const emptyHint = range !== "all" ? "Choose All to see every clip." : tab === "submitted" ? "Clips that editors send for review will show up here." : "Decided clips will show up here.";

  return (
    <div>
      <PageHead title="Review queue" sub="Check clips, approve them, then publish." />
      <div className="tabs" role="tablist" aria-label="Review status">
        {TABS.map(([s, label]) => <button key={s} role="tab" aria-selected={tab === s} className={tab === s ? "active" : ""} onClick={() => setTab(s)}>{label} <span className="tabcount">{data[s].length}</span></button>)}
      </div>
      <div className="filters lib">
        <RangeChips value={range} onChange={setRange} />
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={view === "cards" ? "active" : ""} aria-pressed={view === "cards"} onClick={() => setView("cards")}>Cards</button>
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
        </div>
      </div>
      {err && <div className="error" role="alert">{err}</div>}

      {view === "cards" ? (
        <div className="ccards">
          {rows.map((e) => (
            <div key={e.id} className="ccard">
              <div className={`cthumb${fmtOf(e) === "9:16" ? " v" : ""}`} style={{ background: tint(e.id) }}>
                {thumb(e)}
                <span className="cfmt">{fmtOf(e)}</span><span className="thumbdur">{fmtDur(e.duration_s)}</span>
              </div>
              <div className="cbody">
                <div className="ctitle" title={title(e)}>{title(e)}</div>
                <div className="csub"><span>{tab === "submitted" ? `Sent by ${e.submitted_by_name || "-"}` : `By ${e.submitted_by_name || "-"}`}</span><span>{whenLabel(stamp(e, tab))}</span></div>
                <Reason e={e} />
                {actions(e, true)}
              </div>
            </div>
          ))}
          {!loaded && !err && Array.from({ length: 4 }, (_, i) => <div key={i} className="ccard" aria-hidden="true"><Skel h={150} r={0} /><div className="cbody"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}
        </div>
      ) : (
        <div className="tablewrap">
          <table className="grid">
            <thead><tr><th scope="col">Clip</th><th scope="col">Format</th><th scope="col">Length</th><th scope="col">Submitted by</th><th scope="col">{tab === "submitted" ? "Sent" : "Decided"}</th>{tab !== "submitted" && <th scope="col">Reason / note</th>}<th scope="col"></th></tr></thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id}>
                  <td><span className="rthumb">{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}</span><b>{title(e)}</b></td>
                  <td>{fmtOf(e)}</td><td>{fmtDur(e.duration_s)}</td><td>{e.submitted_by_name}</td><td className="nw">{whenLabel(stamp(e, tab))}</td>
                  {tab !== "submitted" && <td style={{ minWidth: 200 }}><Reason e={e} /></td>}
                  <td className="actions">{tab === "submitted" && <button className="primary" onClick={() => setRev(e)}>Review</button>}{tab === "approved" && <button className="primary" onClick={() => setPub(e)}>Publish</button>} <Link className="btn" to={`/exports/${e.id}`}>{tab === "rejected" ? "Open" : "Details"}</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {loaded && !rows.length && <EmptyState icon="review" title={emptyTitle} hint={emptyHint} />}

      {rev && <ReviewModal item={rev} onClose={() => setRev(null)} onChanged={load} />}
      {pub && <PublishModal item={pub} onClose={() => setPub(null)} />}
    </div>
  );
}
