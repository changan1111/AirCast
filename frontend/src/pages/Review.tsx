import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ExportRow, fmtDate } from "../api";
import PageHead from "../components/PageHead";

export default function Review() {
  const [state, setState] = useState("submitted");
  const [rows, setRows] = useState<ExportRow[]>([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => api<{ items: ExportRow[] }>("GET", `/api/review?state=${state}`).then((d) => setRows(d.items)).catch((e) => setErr(e.message));
    load(); const iv = setInterval(load, 5000); return () => clearInterval(iv);
  }, [state]);
  return (
    <div>
      <PageHead title="Review queue" sub="Check clips and approve them for publishing." />
      <div className="filters">
        <select value={state} onChange={(e) => setState(e.target.value)}><option value="submitted">Waiting for approval</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select>
        <span className="muted">Open an item to watch it, check the thumbnail and decide.</span>
      </div>
      {err && <div className="error">{err}</div>}
      <table className="grid"><thead><tr><th>Clip</th><th>Format</th><th>Length</th><th>Submitted by</th><th>When</th><th></th></tr></thead>
        <tbody>
          {rows.map((e) => (
            <tr key={e.id}>
              <td>{e.has_thumbnail && <img className="mini" src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} alt="" />}<b>{e.title || e.name || `Export ${e.id}`}</b></td>
              <td>{e.preset === "landscape" ? "16:9" : "9:16"}</td><td>{e.duration_s.toFixed(1)} s</td><td>{e.submitted_by_name}</td><td>{fmtDate(e.submitted_at)}</td>
              <td><Link className="btn" to={`/exports/${e.id}`}>{state === "submitted" ? "Review" : "Open"}</Link></td>
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={6} className="center muted">Nothing here.</td></tr>}
        </tbody></table>
    </div>
  );
}
