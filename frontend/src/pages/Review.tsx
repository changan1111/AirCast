import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { EmptyState, Skel } from "../components/States";
import { api, ExportRow, fmtDate, fmtDur, PLATFORM_NAME, Tone } from "../api";
import PageHead from "../components/PageHead";
import RangeChips, { inRange, Range, whenLabel } from "../components/RangeChips";
import { fmtOf, PublishModal, ReviewModal } from "../components/ClipModal";
import ClipCard, { Reason } from "../components/ClipCard";

type RS = "submitted" | "approved" | "rejected";
const TABS: [RS, string][] = [["submitted", "Waiting for approval"], ["approved", "Approved"], ["rejected", "Rejected"]];
/** The moment that matters for this tab: when it was sent, or when it was decided. */
const stamp = (e: ExportRow, s: RS) => (s === "submitted" ? e.submitted_at : e.reviewed_at || e.submitted_at);

export default function Review() {
  const [tab, setTab] = useState<RS>("submitted");
  const [range, setRange] = useState<Range>("all");
  const [sent, setSent] = useState<"all" | "yet" | "out">("all");            // Approved tab only: everything, still to publish, or already published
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

  const rows = data[tab].filter((e) => inRange(stamp(e, tab), range) && (tab !== "approved" || sent === "all" || (sent === "out") === e.published_count > 0));
  const outCount = data.approved.filter((e) => e.published_count > 0).length;
  /** Approved clips show whether they already went out. */
  const badgeOf = (e: ExportRow): [string, Tone] => tab === "submitted" ? ["In review (yet to approve)", "warn"] : tab === "rejected" ? ["Rejected", "bad"]
    : e.published_count > 0 ? ["Published", "ok"] : ["Approved (yet to publish)", "info"];
  const goneOut = (e: ExportRow) => tab === "approved" && e.published_count > 0 && <div className="small okline">Posted to {e.published_platforms.map((p) => PLATFORM_NAME[p] || p).join(", ")}</div>;
  const comingUp = (e: ExportRow) => tab === "approved" && e.scheduled_count > 0 && e.next_scheduled_at && <div className="small">Scheduled · next {fmtDate(e.next_scheduled_at)}</div>;
  const title = (e: ExportRow) => e.title || e.name || `Export ${e.id}`;
  const actions = (e: ExportRow, _wide?: boolean) => (
    <>
      {tab === "submitted" && <button className="primary" onClick={() => setRev(e)}>Review</button>}
      {tab === "approved" && <button className={e.published_count > 0 ? "" : "primary"} onClick={() => setPub(e)}>{e.published_count > 0 ? "Publish again" : "Publish"}</button>}
      <Link className="btn" to={`/exports/${e.id}`}>{tab === "rejected" ? "Open" : "Details"}</Link>
    </>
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
        {tab === "approved" && (
          <div className="fchips" role="group" aria-label="Published or not">
            <button className={`fchip${sent === "all" ? " on" : ""}`} aria-pressed={sent === "all"} onClick={() => setSent("all")}>Both</button>
            <button className={`fchip${sent === "yet" ? " on" : ""}`} aria-pressed={sent === "yet"} onClick={() => setSent("yet")}>Yet to publish <span className="fcount">{data.approved.length - outCount}</span></button>
            <button className={`fchip${sent === "out" ? " on" : ""}`} aria-pressed={sent === "out"} onClick={() => setSent("out")}>Published <span className="fcount">{outCount}</span></button>
          </div>
        )}
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={view === "cards" ? "active" : ""} aria-pressed={view === "cards"} onClick={() => setView("cards")}>Cards</button>
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
        </div>
      </div>
      {err && <div className="error" role="alert">{err}</div>}

      {view === "cards" ? (
        <div className="thumbgrid">
          {rows.map((e) => (
            <ClipCard key={e.id} e={e} badge={badgeOf(e)[0]} tone={badgeOf(e)[1]}
              when={whenLabel(stamp(e, tab))} note={<><div className="muted small">{tab === "submitted" ? "Sent" : "Submitted"} by {e.submitted_by_name || "-"}</div>{goneOut(e)}{comingUp(e)}</>} actions={actions(e, true)} />
          ))}
          {!loaded && !err && Array.from({ length: 4 }, (_, i) => <div key={i} className="thumbcard" aria-hidden="true"><Skel h={150} r={0} /><div className="thumbmeta"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}
        </div>
      ) : (
        <div className="tablewrap">
          <table className="grid">
            <thead><tr><th scope="col">Clip</th><th scope="col">Format</th><th scope="col">Length</th><th scope="col">Submitted by</th><th scope="col">{tab === "submitted" ? "Sent" : "Decided"}</th>{tab !== "submitted" && <th scope="col">Reason / note</th>}<th scope="col"></th></tr></thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id}>
                  <td><span className="rthumb">{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}</span><b>{title(e)}</b>{tab === "approved" && <div><span className={`badge ${badgeOf(e)[1]}`}>{badgeOf(e)[0]}</span></div>}{goneOut(e)}{comingUp(e)}</td>
                  <td>{fmtOf(e)}</td><td>{fmtDur(e.duration_s)}</td><td>{e.submitted_by_name}</td><td className="nw">{whenLabel(stamp(e, tab))}</td>
                  {tab !== "submitted" && <td style={{ minWidth: 200 }}><Reason e={e} /></td>}
                  <td className="actions">{tab === "submitted" && <button className="primary" onClick={() => setRev(e)}>Review</button>}{tab === "approved" && <button className={e.published_count > 0 ? "" : "primary"} onClick={() => setPub(e)}>{e.published_count > 0 ? "Publish again" : "Publish"}</button>} <Link className="btn" to={`/exports/${e.id}`}>{tab === "rejected" ? "Open" : "Details"}</Link></td>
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
