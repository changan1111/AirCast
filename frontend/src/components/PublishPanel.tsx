import { useCallback, useEffect, useState } from "react";
import { OkToast } from "./Feedback";
import { api, ApiError, hasRole, ExportRow, fmtDate, fmtNum, PLATFORM_NAME, Publication, TargetPlatform, toLocalInput } from "../api";
import { useAuth } from "../auth";
import { useDialog } from "./Feedback";
import TemplatePicker, { addText } from "./TemplatePicker";

const BADGE: Record<string, string> = { published: "ok", dry_run_done: "muted", queued: "warn", running: "warn", waiting: "warn", failed: "bad", cancelled: "muted", needs_attention: "bad" };
const LABEL: Record<string, string> = { published: "Published", dry_run_done: "Dry run OK (nothing sent)", queued: "Queued", running: "Publishing…", waiting: "Waiting", failed: "Failed", cancelled: "Cancelled", needs_attention: "Needs a person" };

export default function PublishPanel({ exp, bare }: { exp: ExportRow; bare?: boolean }) {
  const { user } = useAuth();
  const dlg = useDialog();
  const canPublish = hasRole(user, "admin", "approver");
  const [targets, setTargets] = useState<{ enabled: boolean; platforms: TargetPlatform[] } | null>(null);
  const [pubs, setPubs] = useState<Publication[]>([]);
  const [sel, setSel] = useState<Record<number, boolean>>({});
  const [privacy, setPrivacy] = useState<Record<number, string>>({});
  const [custom, setCustom] = useState<Record<number, { open: boolean; title: string; description: string }>>({});   // text written just for one account
  const [check, setCheck] = useState<any>(null);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [when, setWhen] = useState<"now" | "later">("now");
  const [at, setAt] = useState(() => { const d = new Date(Date.now() + 3600e3); d.setMinutes(0, 0, 0); return toLocalInput(d); });
  const atDate = new Date(at);
  const atOk = !isNaN(atDate.getTime()) && atDate.getTime() > Date.now() + 60e3;       // at least a minute ahead

  useEffect(() => { setCustom({}); }, [exp.title, exp.description]);
  const load = useCallback(() => {
    api<Publication[] | { items: Publication[] }>("GET", `/api/exports/${exp.id}/publications`).then((d: any) => setPubs(d.items)).catch(() => {});
    api("GET", "/api/publishing/targets").then((d: any) => setTargets(d)).catch(() => {});
  }, [exp.id]);
  useEffect(() => { load(); const iv = setInterval(load, 3000); return () => clearInterval(iv); }, [load]);

  const text = (id: number) => custom[id] || { open: false, title: exp.title || "", description: exp.description || "" };
  const setText = (id: number, patch: Partial<{ open: boolean; title: string; description: string }>) => setCustom({ ...custom, [id]: { ...text(id), ...patch } });
  /** Only what differs from the clip's own title and description is sent as this platform's own text. */
  const own = (id: number) => { const c = custom[id]; if (!c) return {}; return { ...(c.title !== (exp.title || "") ? { title: c.title } : {}), ...(c.description !== (exp.description || "") ? { description: c.description } : {}) }; };
  const body = () => ({ targets: Object.keys(sel).filter((k) => sel[+k]).map((k): { account_id: number; privacy?: string; title?: string; description?: string } => ({ account_id: +k, ...(privacy[+k] ? { privacy: privacy[+k] } : {}), ...own(+k) })), ...(when === "later" && atOk ? { scheduled_at: atDate.toISOString() } : {}) });
  const preview = async () => {
    setErr(""); setOk("");
    try { setCheck(await api("POST", `/api/exports/${exp.id}/publish/preview`, body())); } catch (e) { setErr((e as ApiError).message); }
  };
  const go = async () => {
    setErr(""); setOk("");
    const b = body();
    const names = b.targets.map((t) => { const a = targets?.platforms.flatMap((p) => p.accounts.map((x) => ({ ...x, platform: p.platform, mode: p.mode }))).find((x) => x.id === t.account_id)!; return `${PLATFORM_NAME[a.platform]} · ${a.label}${a.mode === "dry_run" ? " (DRY RUN)" : ""}`; });
    const pub = b.targets.some((t) => (t.privacy || targets?.platforms.find((p) => p.platform === "youtube")?.default_privacy) === "public" && targets?.platforms.find((p) => p.accounts.some((a) => a.id === t.account_id))?.platform === "youtube");
    const sure = await dlg.confirm({
      title: when === "later" ? "Schedule this post?" : "Publish now?",
      tone: pub ? "danger" : "primary",
      confirmText: when === "later" ? "Schedule" : "Publish",
      body: (
        <>
          <p style={{ margin: "0 0 10px" }}>“{exp.title}” will go to:</p>
          <div className="dlg-chips">{names.map((n) => <span className="dlg-chip" key={n}>{n}</span>)}</div>
          {when === "later" && <p>Scheduled for <b>{fmtDate(atDate.toISOString())}</b> (your computer's time). It posts by itself at that time; until then you can change or cancel it.</p>}
          {pub && <div className="warnbox">The YouTube video will be <b>PUBLIC</b> {when === "later" ? "when it posts" : "immediately"}.</div>}
          {when !== "later" && <p className="muted small" style={{ marginBottom: 0 }}>This cannot be undone from AirCast.</p>}
        </>
      ),
    });
    if (!sure) return;
    try { const r = await api<{ items: Publication[] }>("POST", `/api/exports/${exp.id}/publish`, b); setOk(r.items.some((i) => i.deduplicated) ? "Some targets were already published or in progress; nothing was duplicated." : when === "later" ? `Scheduled for ${fmtDate(atDate.toISOString())}.` : "Queued."); setSel({}); setCheck(null); load(); }
    catch (e) { setErr((e as ApiError).message); }
  };
  const act = async (p: Publication, what: string, payload?: any) => {
    setErr(""); setOk("");
    try { await api("POST", `/api/publications/${p.id}/${what}`, payload); load(); return true; } catch (e) { setErr((e as ApiError).message); return false; }
  };
  const reschedule = async (p: Publication) => {
    const v = await dlg.prompt({ title: "Reschedule this post", label: "New date and time (your computer's time)", type: "datetime-local", initial: toLocalInput(new Date(p.scheduled_at || Date.now())), confirmText: "Reschedule", required: true });
    if (!v) return;
    const d = new Date(v);
    if (isNaN(d.getTime())) { setErr("That date and time was not understood."); return; }
    act(p, "reschedule", { scheduled_at: d.toISOString() });
  };
  const abort = async (p: Publication) => {
    if (!(await dlg.confirm({ title: "Abort this scheduled post?", body: `It will NOT be posted to ${PLATFORM_NAME[p.platform]} at ${p.scheduled_at ? fmtDate(p.scheduled_at) : "its time"}.`, confirmText: "Abort post", cancelText: "Keep it", tone: "danger" }))) return;
    if (await act(p, "cancel")) setOk("Scheduled post aborted.");
  };
  const abortAll = async () => {
    const n = pubs.filter((p) => p.scheduled).length;
    if (!(await dlg.confirm({ title: `Abort all ${n} scheduled posts?`, body: "None of them will be posted. Posts that have already started are not affected.", confirmText: "Abort all", cancelText: "Keep them", tone: "danger" }))) return;
    setErr("");
    try { const r = await api<{ aborted: number }>("POST", `/api/exports/${exp.id}/publications/abort-scheduled`); setOk(`${r.aborted} scheduled post${r.aborted === 1 ? "" : "s"} aborted.`); load(); } catch (e) { setErr((e as ApiError).message); }
  };
  const resolve = async (p: Publication) => {
    const a = await dlg.choose({
      title: "What happened to this post?", body: "First check the account on the platform, then choose:", confirmText: "Continue",
      options: [
        { value: "published", label: "It IS posted", hint: "You will enter its link." },
        { value: "retry", label: "It is NOT there: try again", hint: "May create a duplicate if you are wrong." },
        { value: "discard", label: "Forget this attempt" },
      ],
    });
    if (a === "published") { const url = await dlg.prompt({ title: "Link to the post", label: "URL of the post on the platform", placeholder: "https://…", required: true, confirmText: "Save" }); if (url) act(p, "resolve", { action: "mark_published", external_url: url }); }
    else if (a === "retry") { if (await dlg.confirm({ title: "Retry anyway?", body: "Retry may create a duplicate if the first attempt actually posted.", confirmText: "Retry", tone: "danger" })) act(p, "resolve", { action: "retry_anyway", confirm: true }); }
    else if (a === "discard") { const note = await dlg.prompt({ title: "Forget this attempt", label: "Reason (optional)", confirmText: "Discard" }); if (note !== null) act(p, "resolve", { action: "discard", note }); }
  };

  if (exp.review_state !== "approved" && !pubs.length) return <div className={bare ? "pubbare" : "panel"}>{!bare && <h3>5 · Publish</h3>}<div className="muted">Publishing becomes available after the export is approved.</div></div>;
  return (
    <div className={bare ? "pubbare" : "panel"}>
      {!bare && <h3>5 · Publish</h3>}
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      {targets && !targets.enabled && <div className="warnbox">Publishing is switched OFF by an administrator.</div>}
      {canPublish && exp.review_state === "approved" && targets && (
        <div>
          {targets.platforms.map((p) => (
            <div key={p.platform} style={{ marginBottom: 8 }}>
              <b>{PLATFORM_NAME[p.platform]}</b> <span className={`badge ${p.mode === "live" ? "ok" : p.mode === "dry_run" ? "warn" : "muted"}`}>{p.mode === "dry_run" ? "dry run" : p.mode}</span>
              {!p.accounts.length && <span className="muted small"> no account connected</span>}
              {p.accounts.map((a) => {
                const blocked = p.mode === "off" || !a.enabled || ["reauth_required", "revoked"].includes(a.credential_status);
                return (
                  <div key={a.id}>
                  <label className="checklist" style={{ opacity: blocked ? 0.5 : 1 }}>
                    <input type="checkbox" disabled={blocked} checked={!!sel[a.id]} onChange={(e) => setSel({ ...sel, [a.id]: e.target.checked })} />
                    {a.label}{a.external_name ? ` (${a.external_name})` : ""}
                    {a.credential_status !== "ok" && <span className="badge bad" style={{ marginLeft: 6 }}>{a.credential_status === "expiring" ? "token expiring" : "needs reconnecting"}</span>}
                    {p.platform === "youtube" && sel[a.id] && (
                      <select style={{ marginLeft: 8, width: "auto" }} value={privacy[a.id] || a.privacy || "private"} onChange={(e) => setPrivacy({ ...privacy, [a.id]: e.target.value })}>
                        <option value="private">private</option><option value="unlisted">unlisted</option><option value="public">PUBLIC</option></select>)}
                  </label>
                  {sel[a.id] && (
                    <div className="platedit">
                      <button type="button" className="linkbtn" aria-expanded={text(a.id).open} onClick={() => setText(a.id, { open: !text(a.id).open })}>
                        {text(a.id).open ? "▾" : "▸"} Text for {PLATFORM_NAME[p.platform]}{Object.keys(own(a.id)).length ? " (changed)" : ""}
                      </button>
                      {text(a.id).open && (
                        <div className="platbox">
                          <label>Title <span className="counter">{[...text(a.id).title].length}</span><input value={text(a.id).title} maxLength={300} onChange={(ev) => setText(a.id, { title: ev.target.value })} /></label>
                          <TemplatePicker kind="title" platform={p.platform} current={text(a.id).title} onInsert={(t) => setText(a.id, { title: addText(text(a.id).title, t, "title") })} />
                          <label>Description <span className="counter">{[...text(a.id).description].length}</span><textarea className="tplbody" value={text(a.id).description} maxLength={5000} onChange={(ev) => setText(a.id, { description: ev.target.value })} /></label>
                          <TemplatePicker kind="description" platform={p.platform} current={text(a.id).description} onInsert={(t) => setText(a.id, { description: addText(text(a.id).description, t, "description") })} />
                          {p.platform === "x" && <div className="muted small">X uses the title as the post text. The first line of the description is added only if an administrator turned that on.</div>}
                          <div className="muted small">Only sent to this account. The clip's own title and description stay as they are. Press Check to see exactly what will be sent.</div>
                          {Object.keys(own(a.id)).length > 0 && <button type="button" onClick={() => { const n = { ...custom }; delete n[a.id]; setCustom(n); }}>Use the clip's text again</button>}
                        </div>
                      )}
                    </div>
                  )}
                  </div>
                );
              })}
            </div>
          ))}
          <div className="btnrow" style={{ marginTop: 10 }}>
            <label className="checklist" style={{ margin: 0 }}><input type="radio" checked={when === "now"} onChange={() => setWhen("now")} /> Publish now</label>
            <label className="checklist" style={{ margin: 0 }}><input type="radio" checked={when === "later"} onChange={() => setWhen("later")} /> Schedule for</label>
            <input type="datetime-local" value={at} disabled={when !== "later"} onChange={(e) => setAt(e.target.value)} style={{ width: "auto" }} />
          </div>
          {when === "later" && !atOk && <div className="warnbox small">Choose a time at least a minute from now.</div>}
          <p><button onClick={preview} disabled={!Object.values(sel).some(Boolean)}>Check</button> <button className="primary" onClick={go} disabled={!Object.values(sel).some(Boolean) || (when === "later" && !atOk)}>{when === "later" ? "Schedule" : "Publish"}</button></p>
          {check && (
            <div className={check.ok ? "okbox" : "error"}>
              {check.problems.map((p: any, i: number) => <div key={i}>✘ {p.message}</div>)}
              {check.targets.map((t: any) => <div key={t.account_id} className="small"><b>{PLATFORM_NAME[t.platform] || t.label}</b> [{t.mode}] will send: <span className="mono">{JSON.stringify(t.metadata).slice(0, 400)}</span>{t.warnings.map((w: string, i: number) => <div key={i}>⚠ {w}</div>)}</div>)}
            </div>
          )}
        </div>
      )}
      {!canPublish && exp.review_state === "approved" && <div className="muted small">Only the social media team (approver) or an administrator can publish.</div>}
      {canPublish && pubs.filter((p) => p.scheduled).length > 1 && <div style={{ margin: "8px 0" }}><button className="danger" onClick={abortAll}>Abort all scheduled posts ({pubs.filter((p) => p.scheduled).length})</button></div>}
      {pubs.length > 0 && (
        <div className="publist">
          {pubs.map((p) => (
            <div className="pubrow" key={p.id}>
              <div className="pubwhere"><b>{PLATFORM_NAME[p.platform]}</b><div className="muted small">{p.account_label}{p.mode === "dry_run" ? " · dry run" : ""}</div></div>
              <div className="pubstatus"><span className={`badge ${p.scheduled ? "info" : BADGE[p.state]}`}>{p.scheduled ? "Scheduled" : LABEL[p.state]}</span>
                {p.scheduled && p.scheduled_at && <div className="muted small">posts {fmtDate(p.scheduled_at)}</div>}
                {p.state === "waiting" && p.next_run_at && <div className="muted small">next try {fmtDate(p.next_run_at)}</div>}
                {p.state === "queued" && p.attempts > 0 && <div className="muted small">attempt {p.attempts}, resuming…</div>}</div>
              <div className="pubres small">{p.external_url ? <a href={p.external_url} target="_blank" rel="noreferrer">{p.external_url}</a> : p.last_error}
                {p.state === "needs_attention" && <div className="error small">The result is uncertain. Check the platform before doing anything: AirCast will not retry on its own.</div>}
                {p.warnings.map((w, i) => <div key={i} className="muted">{w}</div>)}
                {p.state === "published" && p.mode === "live" && (
                  <div className="small" style={{ marginTop: 4 }}>
                    {p.metrics.views != null || p.metrics.likes != null
                      ? <span title={p.metrics.fetched_at ? `read ${fmtDate(p.metrics.fetched_at)}` : ""}>👁 {fmtNum(p.metrics.views)} · 👍 {fmtNum(p.metrics.likes)} · 💬 {fmtNum(p.metrics.comments)}{p.metrics.shares != null ? ` · ↗ ${fmtNum(p.metrics.shares)}` : ""}</span>
                      : <span className="muted">numbers not read yet</span>}
                    {p.metrics_detail && p.metrics_status !== "ok" && <div className="muted">{p.metrics_detail}</div>}
                  </div>)}</div>
              <div className="pubact">
                {canPublish && p.scheduled && <button onClick={() => act(p, "publish-now")}>Publish now</button>}
                {canPublish && p.scheduled && <button onClick={() => reschedule(p)}>Reschedule…</button>}
                {canPublish && p.state === "published" && p.mode === "live" && <button onClick={() => act(p, "metrics/refresh").then((done) => { if (done) setOk("The numbers will be read again within a couple of minutes."); })}>Refresh numbers</button>}
                {canPublish && ["failed"].includes(p.state) && <button onClick={() => act(p, "retry")}>{p.error_class === "missed_schedule" ? "Post now" : "Retry"}</button>}
                {canPublish && p.state === "waiting" && <button onClick={() => act(p, "retry")}>Retry now</button>}
                {canPublish && p.scheduled && <button className="danger" onClick={() => abort(p)}>Abort</button>}
                {canPublish && !p.scheduled && ["queued", "waiting"].includes(p.state) && <button onClick={() => act(p, "cancel")}>Cancel</button>}
                {hasRole(user, "admin") && ["needs_attention", "published"].includes(p.state) && <button onClick={() => resolve(p)}>Resolve…</button>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
