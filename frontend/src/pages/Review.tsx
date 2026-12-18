import { useEffect, useState } from "react";
import { EmptyState, SkelRows } from "../components/States";
import { Link } from "react-router-dom";
import { api, ExportRow, fmtDate } from "../api";
import PageHead from "../components/PageHead";

export default function Review() {
  const [state, setState] = useState("submitted");
  const [rows, setRows] = useState<ExportRow[]>([]);
  const [err, setErr] = useState(""), [loaded, setLoaded] = useState(false);
  useEffect(() => {
    const load = () => api<{ items: ExportRow[] }>("GET", `/api/review?state=${state}`).then((d) => { setRows(d.items); setLoaded(true); }).catch((e) => setErr(e.message));
    load(); const iv = setInterval(load, 5000); return () => clearInterval(iv);
  }, [state]);
  return (
    <div>
      <PageHead title="Review queue" sub="Check clips and approve them for publishing." />
      <div className="filters">
        <select value={state} onChange={(e) => setState(e.target.value)}><option value="submitted">Waiting for approval</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select>
        <span className="muted">Open an item to watch it, check the thumbnail and decide.</span>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      <table className="grid"><thead><tr><th scope="col">Clip</th><th scope="col">Format</th><th scope="col">Length</th><th scope="col">Submitted by</th><th scope="col">When</th><th scope="col"></th></tr></thead>
        <tbody>
          {rows.map((e) => (
            <tr key={e.id}>
              <td>{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}<b>{e.title || e.name || `Export ${e.id}`}</b></td>
              <td>{e.preset === "landscape" ? "16:9" : "9:16"}</td><td>{e.duration_s.toFixed(1)} s</td><td>{e.submitted_by_name}</td><td>{fmtDate(e.submitted_at)}</td>
              <td><Link className="btn" to={`/exports/${e.id}`}>{state === "submitted" ? "Review" : "Open"}</Link></td>
            </tr>
          ))}
          {!loaded && !err && <SkelRows rows={4} cols={6} />}
          {loaded && !rows.length && <tr><td colSpan={6}><EmptyState icon="review" title={state === "submitted" ? "Nothing is waiting for approval" : "Nothing here"} hint={state === "submitted" ? "Clips that editors send for review will show up here." : "Change the filter above to see other clips."} /></td></tr>}
        </tbody></table>
    </div>
  );
}
