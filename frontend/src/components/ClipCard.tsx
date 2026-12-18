import { ReactNode } from "react";
import { ExportRow, fmtBytes, fmtDur } from "../api";
import { fmtOf } from "./ClipModal";

/** A steady colour per clip, shown behind (or instead of) the thumbnail. */
export const tint = (id: number) => { const h = (id * 47) % 360; return `linear-gradient(135deg, hsl(${h} 52% 30%), hsl(${(h + 28) % 360} 58% 13%))`; };

/** The reason or note an approver left, shown right on the card or row. */
export function Reason({ e }: { e: ExportRow }) {
  if (e.review_state !== "approved" && e.review_state !== "rejected") return null;
  const bad = e.review_state === "rejected";
  return (
    <div className={`creason ${bad ? "bad" : "ok"}`}>
      <b>{bad ? "Rejected" : "Approved"} by {e.reviewed_by_name || "-"}</b>
      {e.review_note ? <span>“{e.review_note}”</span> : <span className="muted">{bad ? "No reason given" : "No note"}</span>}
    </div>
  );
}

/** Same card as the Recordings page (16:9 picture, status pill, length badge, name, date and size), with room for a reason and buttons. */
export default function ClipCard({ e, badge, tone, when, progress, note, actions }: {
  e: ExportRow; badge: string; tone: "ok" | "warn" | "bad" | "muted"; when: string; progress?: number | null; note?: ReactNode; actions?: ReactNode;
}) {
  const name = e.title || e.name || `Export ${e.id}`;
  return (
    <div className="thumbcard rcard">
      <div className={`thumbimg${fmtOf(e) === "9:16" ? " v" : ""}`} style={{ background: tint(e.id) }}>
        {e.has_thumbnail && <img src={`/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}`} loading="lazy" alt="" />}
        <span className={`thumbbadge ${tone === "ok" ? "" : tone}`}>{badge}</span>
        <span className="thumbdur">{fmtDur(e.duration_s)}</span>
      </div>
      <div className="thumbmeta">
        <div className="thumbname" title={name}>{name}</div>
        <div className="thumbsub"><span>{when} · {fmtOf(e)}</span><span>{e.output_size ? fmtBytes(e.output_size) : ""}</span></div>
        {progress != null && <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)}><div style={{ width: `${Math.round(progress * 100)}%` }} /></div>}
        <Reason e={e} />
        {note}
        {actions && <div className="cact">{actions}</div>}
      </div>
    </div>
  );
}
