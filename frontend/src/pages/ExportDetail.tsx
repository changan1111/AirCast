import { useCallback, useEffect, useRef, useState } from "react";
import { OkToast } from "../components/Feedback";
import { PageSkel } from "../components/States";
import { Link, useParams } from "react-router-dom";
import { api, ExportRow, hasRole, fmtBytes, fmtDate, upload } from "../api";
import { useAuth } from "../auth";
import PublishPanel from "../components/PublishPanel";
import TemplatePicker, { addText } from "../components/TemplatePicker";

// Guidance only. Platform limits change: Phase 3 re-verifies them against each API before publishing.
const LIMITS = [
  { name: "YouTube", title: 100, desc: 5000 },
  { name: "Instagram", title: null as number | null, desc: 2200 },
  { name: "X", title: null as number | null, desc: 280 },
];

export default function ExportDetail() {
  const { id } = useParams();
  const { user } = useAuth();
  const [e, setE] = useState<ExportRow | null>(null);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [title, setTitle] = useState(""), [desc, setDesc] = useState(""), [name, setName] = useState("");
  const [chk, setChk] = useState({ audio_video_checked: false, thumbnail_checked: false, title_checked: false, crop_checked: false });
  const [reason, setReason] = useState(""), [note, setNote] = useState("");
  const [v, setV] = useState(0);
  const vref = useRef<HTMLVideoElement>(null);
  const dirty = useRef(false);

  const load = useCallback(async () => {
    try {
      const x = await api<ExportRow>("GET", `/api/exports/${id}`);
      setE(x);
      if (!dirty.current) { setTitle(x.title || ""); setDesc(x.description || ""); setName(x.name || ""); }
    } catch (ex: any) { setErr(ex.message); }
  }, [id]);
  useEffect(() => { load(); const iv = setInterval(() => { if (!dirty.current) load(); }, 3000); return () => clearInterval(iv); }, [load]);

  if (!e) return err ? <div className="error" role="alert">{err}</div> : <PageSkel />;
  const mine = hasRole(user, "admin") || e.created_by === user?.id;
  const fps = e.fps_num / e.fps_den;
  const isSubmitter = (e as any).submitted_by === user?.id, isApprover = hasRole(user, "admin", "approver");
  const canReview = e.review_state === "submitted" && (isSubmitter ? !!user?.approve_own : isApprover);
  const wrap = async (f: () => Promise<any>, okMsg?: string) => {
    setErr(""); setOk("");
    try { const r = await f(); if (r && r.id) setE(r); if (okMsg) setOk(okMsg); setV((x) => x + 1); return r; } catch (ex: any) { setErr(ex.message); }
  };
  const saveMeta = () => wrap(async () => { const r = await api<ExportRow>("PATCH", `/api/exports/${e.id}/metadata`, { title, description: desc, name }); dirty.current = false; return r; }, "Saved.");
  const pickFrame = () => wrap(() => {
    const t = vref.current?.currentTime ?? 0;
    return api<ExportRow>("POST", `/api/exports/${e.id}/thumbnail/frame`, { frame: Math.floor(t * fps + 1e-3) });
  }, "Thumbnail set from the current video frame.");
  const pickCand = (n: number) => wrap(() => api<ExportRow>("POST", `/api/exports/${e.id}/thumbnail/candidate`, { index: n }), "Thumbnail set.");
  const doUpload = (f: File) => wrap(async () => { const fd = new FormData(); fd.append("file", f); return upload<ExportRow>(`/api/exports/${e.id}/thumbnail/upload`, fd); }, "Thumbnail uploaded.");
  const submit = () => wrap(async () => { if (dirty.current) await saveMeta(); return api<ExportRow>("POST", `/api/exports/${e.id}/submit`, chk); }, "Submitted for approval.");
  const approve = () => wrap(() => api<ExportRow>("POST", `/api/exports/${e.id}/approve`, { note: note || null }), "Approved for publishing.");
  const reject = () => wrap(() => api<ExportRow>("POST", `/api/exports/${e.id}/reject`, { reason }), "Rejected; the editor has been given your reason.");
  const ready = e.state === "ready";
  const locked = e.review_state === "submitted";
  const set = (k: keyof typeof chk) => (ev: React.ChangeEvent<HTMLInputElement>) => setChk({ ...chk, [k]: ev.target.checked });
  const thumbUrl = `/api/exports/${e.id}/thumbnail?v=${e.metadata_updated_at || ""}${v}`;

  return (
    <div>
      <div className="crumbs"><Link to="/exports">‹ Exports</Link> / <b>#{e.id} {e.title || e.name || ""}</b></div>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      {!ready && <div className="warnbox">This export is <b>{e.state}</b>{e.error ? `: ${e.error}` : ""}. Review tools appear when it is ready.</div>}
      <div className="detail">
        <div>
          <div className="panel">
            {e.provisional && <div className="warnbox"><b>Provisional clip.</b> Cut from the live capture while the recording was still being written. {e.superseded_by
              ? <>The final-quality version cut from the finished original is <Link to={`/exports/${e.superseded_by}`}>export #{e.superseded_by}</Link>.</>
              : "When the recording ends, AirCast cuts the same frames from the original and links it here."}</div>}
            <h3>1 · Watch the final MP4</h3>
            {ready ? <video ref={vref} controls src={`/api/exports/${e.id}/media`} style={{ width: "100%", maxHeight: 520, background: "#000" }} /> : <div className="muted">Not available yet.</div>}
            <div className="muted small">{e.stack ? `${e.stack.layout === "side" ? `16:9 news 1920×1080, text pane on the ${e.stack.pane === "left" ? "left" : "right"}` : "9:16 stacked 1080×1920"}${e.stack.clip_b ? `, second clip ${e.stack.clip_b.filename}` : ", one clip"}, sound from ${e.stack.audio === "a" ? "the main clip" : e.stack.audio === "b" ? "the second clip" : "both clips"}` : e.preset === "landscape" ? "16:9 landscape 1920×1080" : `9:16 vertical 1080×1920, crop position ${Math.round(e.crop_pos * 100)}%`} · {e.in_tc} → {e.out_tc} · {e.duration_s.toFixed(2)} s clip{e.branding_template_name ? ` · branding “${e.branding_template_name}”` : " · no branding"}{e.output_size ? ` · ${fmtBytes(e.output_size)}` : ""}</div>
            {ready && (
              <div className="checks small" style={{ marginTop: 8 }}>
                Automatic checks: {e.validation?.checks?.frames} frames (expected {e.total_frames}) · A/V difference {e.validation?.checks?.av_diff_ms ?? "n/a"} ms · first clip frame {edge(e.validation?.edges?.first)} · last clip frame {edge(e.validation?.edges?.last)}.
                <div className="muted">These checks do not replace watching the clip: listen to the sound, look at the crop and the graphics.</div>
              </div>
            )}
            {ready && <p><a className="btn" href={`/api/exports/${e.id}/download`}>Download MP4</a></p>}
          </div>
          {ready && (
            <div className="panel">
              <h3>2 · Thumbnail</h3>
              <div style={{ display: "flex", gap: 14, alignItems: "flex-start", flexWrap: "wrap" }}>
                {e.has_thumbnail ? <img className="tmbimg" style={{ maxHeight: 220 }} src={thumbUrl} alt="current thumbnail" /> : <div className="muted">No thumbnail</div>}
                <div>
                  <div className="muted small">Current: {e.thumbnail_source === "frame" ? `frame ${e.thumbnail_frame} of the video` : e.thumbnail_source === "upload" ? "uploaded image" : "automatic pick"}</div>
                  <p><button disabled={!mine || locked} onClick={pickFrame} title="Pause the video above on the frame you want">Use the frame shown in the player</button></p>
                  <label className="small">Upload an image (PNG/JPEG/WebP, ≤ 5 MB; it is cropped to {e.preset === "landscape" ? "16:9" : "9:16"})
                    <input type="file" accept="image/png,image/jpeg,image/webp" disabled={!mine || locked} onChange={(ev) => ev.target.files?.[0] && doUpload(ev.target.files[0])} /></label>
                </div>
              </div>
              <div className="muted small" style={{ margin: "8px 0 4px" }}>Suggested frames from the clip (click to use):</div>
              <div className="thumbs">{(e.thumbnail_candidates || []).map((c) => <img key={c.index} src={`/api/exports/${e.id}/thumbnail/candidates/${c.index}`} onClick={() => mine && !locked && pickCand(c.index)} className={e.thumbnail_frame === c.frame && e.thumbnail_source !== "upload" ? "cur" : ""} alt={`candidate ${c.index}`} />)}</div>
            </div>
          )}
        </div>
        <div>
          {ready && (
            <div className="panel">
              <h3>3 · Title and description</h3>
              <label>Title <span className={`counter ${[...title].length > 100 ? "over" : ""}`}>{[...title].length}/100</span>
                <input value={title} disabled={!mine || locked} maxLength={100} onChange={(ev) => { dirty.current = true; setTitle(ev.target.value); }} /></label>
              <TemplatePicker kind="title" current={title} disabled={!mine || locked} onInsert={(t) => { dirty.current = true; setTitle(addText(title, t, "title")); }} />
              <label>Description <span className="counter">{[...desc].length}</span>
                <textarea className="tplbody" value={desc} disabled={!mine || locked} maxLength={5000} onChange={(ev) => { dirty.current = true; setDesc(ev.target.value); }} /></label>
              <TemplatePicker kind="description" current={desc} disabled={!mine || locked} onInsert={(t) => { dirty.current = true; setDesc(addText(desc, t, "description")); }} />
              <label>Internal name (not published)<input value={name} disabled={!mine || locked} maxLength={200} onChange={(ev) => { dirty.current = true; setName(ev.target.value); }} /></label>
              <div className="muted small">Platform guidance (re-verified before publishing in Phase 3): {LIMITS.map((l) => `${l.name} ${l.title ? `title ≤ ${l.title}, ` : ""}text ≤ ${l.desc}`).join(" · ")}. {desc.length > 280 ? "The description is longer than X allows; a shorter text will be needed for X." : ""}</div>
              <p><button className="primary" disabled={!mine || locked || [...title].length > 100} onClick={saveMeta}>Save</button></p>
              {locked && <div className="muted small">Locked while awaiting approval. Any later change withdraws the submission.</div>}
            </div>
          )}
          {ready && (
            <div className="panel">
              <h3>4 · Approval</h3>
              {e.review_state !== "draft" && (
                <div className={`rv ${e.review_state}`}>
                  <b>{e.review_state === "submitted" ? "Waiting for approval" : e.review_state === "approved" ? "Approved for publishing" : "Rejected"}</b>
                  {e.review_state === "submitted" && <div className="small">Submitted by {e.submitted_by_name} · {fmtDate(e.submitted_at)}</div>}
                  {e.review_state !== "submitted" && <div className="small">By {e.reviewed_by_name} · {fmtDate(e.reviewed_at)}{e.review_note ? ` — “${e.review_note}”` : ""}</div>}
                </div>
              )}
              {mine && !locked && (
                <div className="checklist">
                  <div className="muted small">Before you submit, confirm you have:</div>
                  <label><input type="checkbox" checked={chk.audio_video_checked} onChange={set("audio_video_checked")} /> played the whole clip and checked sound and picture</label>
                  {e.preset === "vertical" && <label><input type="checkbox" checked={chk.crop_checked} onChange={set("crop_checked")} /> {e.stack ? "checked both clips are framed correctly and the text row is right" : "checked the 9:16 crop frames the right subject"}</label>}
                  <label><input type="checkbox" checked={chk.thumbnail_checked} onChange={set("thumbnail_checked")} /> checked the thumbnail</label>
                  <label><input type="checkbox" checked={chk.title_checked} onChange={set("title_checked")} /> checked the title and description</label>
                  <button className="primary" onClick={submit}>Submit for approval</button>
                  <div className="muted small">The social media team makes the final decision. Nothing is published automatically.</div>
                </div>
              )}
              {canReview && (
                <div>
                  <label>Note (optional)<input value={note} onChange={(ev) => setNote(ev.target.value)} /></label>
                  <button className="primary" onClick={approve}>Approve</button>
                  <label>Reason for rejection<input value={reason} onChange={(ev) => setReason(ev.target.value)} placeholder="What must be fixed?" /></label>
                  <button disabled={reason.trim().length < 3} onClick={reject}>Reject</button>
                  <div className="muted small">You cannot approve a clip you submitted yourself.</div>
                </div>
              )}
            </div>
          )}
          {ready && <PublishPanel exp={e} />}
        </div>
      </div>
    </div>
  );
}

function edge(x: any) {
  if (!x) return "not checked";
  if (x.ok === true) return "✔ matches source";
  if (x.ok === false) return "✘ MISMATCH";
  return "inconclusive (static picture)";
}
