import { ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { api, ApiError, ExportRow, fmtBytes, fmtDate, fmtDur, hasRole } from "../api";
import { useAuth } from "../auth";
import { useToast } from "./Feedback";
import PublishPanel from "./PublishPanel";

/** "16:9" or "9:16" for any export, including the news layouts. */
export const fmtOf = (e: Pick<ExportRow, "preset" | "stack">) => (e.stack ? (e.stack.layout === "side" ? "16:9" : "9:16") : e.preset === "landscape" ? "16:9" : "9:16");

/** One big window over the page. Esc, the X button, or a click outside closes it. */
export function Modal({ title, sub, onClose, children, foot, narrow }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; foot?: ReactNode; narrow?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    ref.current?.focus();
    const h = (e: KeyboardEvent) => { if (e.key === "Escape" && !document.querySelector(".dlg")) closeRef.current(); };
    window.addEventListener("keydown", h);
    return () => { window.removeEventListener("keydown", h); document.body.style.overflow = prev; before?.focus?.(); };
  }, []);
  return createPortal(
    <div className="mdl-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={ref} className={`mdl${narrow ? " narrow" : ""}`} role="dialog" aria-modal="true" aria-labelledby="mdl-title" tabIndex={-1}>
        <div className="mdl-head">
          <div style={{ minWidth: 0 }}><h3 id="mdl-title">{title}</h3>{sub && <div className="muted small">{sub}</div>}</div>
          <button className="mdl-x" onClick={onClose} aria-label="Close" title="Close">✕</button>
        </div>
        <div className="mdl-body">{children}</div>
        {foot && <div className="mdl-foot">{foot}</div>}
      </div>
    </div>, document.body);
}

/** Watch the clip, read the title, then approve it or send it back with a reason. */
export function ReviewModal({ item, onClose, onChanged }: { item: ExportRow; onClose: () => void; onChanged: () => void }) {
  const { user } = useAuth();
  const toast = useToast();
  const [e, setE] = useState<ExportRow>(item);
  const [text, setText] = useState(""), [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  useEffect(() => { api<ExportRow>("GET", `/api/exports/${item.id}`).then(setE).catch(() => undefined); }, [item.id]);

  const isSubmitter = (e as any).submitted_by === user?.id, isApprover = hasRole(user, "admin", "approver");
  const canReview = e.review_state === "submitted" && (isSubmitter ? !!user?.approve_own : isApprover);
  const own = e.review_state === "submitted" && !canReview && (e as any).submitted_by === user?.id;
  const act = async (what: "approve" | "reject") => {
    setBusy(true); setErr("");
    try {
      await api("POST", `/api/exports/${e.id}/${what}`, what === "approve" ? { note: text.trim() || null } : { reason: text.trim() });
      toast.ok(what === "approve" ? "Approved for publishing." : "Rejected. The editor can see your reason.");
      onChanged(); onClose();
    } catch (x) { setErr((x as ApiError).message); setBusy(false); }
  };
  const c = e.validation?.checks;
  return (
    <Modal title={e.title || e.name || `Export ${e.id}`} sub={`${fmtOf(e)} · ${fmtDur(e.duration_s)}${e.output_size ? ` · ${fmtBytes(e.output_size)}` : ""} · submitted by ${e.submitted_by_name || "-"}, ${fmtDate(e.submitted_at)}`} onClose={onClose}
      foot={<>
        <Link className="btn ghost" to={`/exports/${e.id}`} onClick={onClose}>Open full details</Link>
        <span style={{ flex: 1 }} />
        <button onClick={onClose}>Close</button>
        {canReview && <button className="danger" disabled={busy || text.trim().length < 3} onClick={() => act("reject")} title={text.trim().length < 3 ? "Write what must be fixed first" : ""}>Reject</button>}
        {canReview && <button className="primary" disabled={busy} onClick={() => act("approve")}>Approve</button>}
      </>}>
      <div className="mdl-grid">
        <div>
          <video className="mdl-video" controls preload="metadata" src={`/api/exports/${e.id}/media`} poster={e.has_thumbnail ? `/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}` : undefined} />
          {c && <div className="muted small" style={{ marginTop: 8 }}>Automatic checks: {c.frames} frames (expected {e.total_frames ?? e.n_frames}) · A/V difference {c.av_diff_ms ?? "n/a"} ms. They do not replace watching the clip.</div>}
        </div>
        <div>
          <h4 className="mdl-h">Title</h4>
          <div className="mdl-text">{e.title || <span className="muted">No title</span>}</div>
          <h4 className="mdl-h">Description</h4>
          <div className="mdl-text">{e.description || <span className="muted">No description</span>}</div>
          {e.review_state !== "submitted" && e.review_state !== "draft" && (
            <div className={`rv ${e.review_state}`}>
              <b>{e.review_state === "approved" ? "Approved for publishing" : "Rejected"}</b>
              <div className="small">By {e.reviewed_by_name} · {fmtDate(e.reviewed_at)}</div>
              {e.review_note && <div className="rv-note">“{e.review_note}”</div>}
            </div>
          )}
          {err && <div className="error" role="alert">{err}</div>}
          {canReview && (
            <label>Comment <span className="muted small">(needed to reject, optional to approve)</span>
              <textarea value={text} onChange={(ev) => setText(ev.target.value)} placeholder="What must be fixed, or a note for the social media team…" style={{ minHeight: 90 }} /></label>
          )}
          {own && <div className="warnbox">You submitted this clip, so someone else has to approve it.</div>}
        </div>
      </div>
    </Modal>
  );
}

/** Everything needed to publish an approved clip, in one window. */
export function PublishModal({ item, onClose }: { item: ExportRow; onClose: () => void }) {
  return (
    <Modal narrow title={<>Publish “{item.title || item.name || `Export ${item.id}`}”</>} sub={`${fmtOf(item)} · ${fmtDur(item.duration_s)}${item.review_note ? ` · approved: “${item.review_note}”` : ""}`} onClose={onClose}
      foot={<><Link className="btn ghost" to={`/exports/${item.id}`} onClick={onClose}>Open full details</Link><span style={{ flex: 1 }} /><button onClick={onClose}>Close</button></>}>
      <PublishPanel exp={item} bare />
    </Modal>
  );
}
