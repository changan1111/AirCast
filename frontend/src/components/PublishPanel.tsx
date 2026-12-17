import { useCallback, useEffect, useState } from "react";
import { api, ApiError, ExportRow, fmtDate, PLATFORM_NAME, Publication, TargetPlatform } from "../api";
import { useAuth } from "../auth";

const BADGE: Record<string, string> = { published: "ok", dry_run_done: "muted", queued: "warn", running: "warn", waiting: "warn", failed: "bad", cancelled: "muted", needs_attention: "bad" };
const LABEL: Record<string, string> = { published: "Published", dry_run_done: "Dry run OK (nothing sent)", queued: "Queued", running: "Publishing…", waiting: "Waiting", failed: "Failed", cancelled: "Cancelled", needs_attention: "Needs a person" };

export default function PublishPanel({ exp }: { exp: ExportRow }) {
  const { user } = useAuth();
  const canPublish = user?.role === "admin" || user?.role === "approver";
  const [targets, setTargets] = useState<{ enabled: boolean; platforms: TargetPlatform[] } | null>(null);
  const [pubs, setPubs] = useState<Publication[]>([]);
  const [sel, setSel] = useState<Record<number, boolean>>({});
  const [privacy, setPrivacy] = useState<Record<number, string>>({});
  const [check, setCheck] = useState<any>(null);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");

  const load = useCallback(() => {
    api<Publication[] | { items: Publication[] }>("GET", `/api/exports/${exp.id}/publications`).then((d: any) => setPubs(d.items)).catch(() => {});
    api("GET", "/api/publishing/targets").then((d: any) => setTargets(d)).catch(() => {});
  }, [exp.id]);
  useEffect(() => { load(); const iv = setInterval(load, 3000); return () => clearInterval(iv); }, [load]);

  const body = () => ({ targets: Object.keys(sel).filter((k) => sel[+k]).map((k) => ({ account_id: +k, ...(privacy[+k] ? { privacy: privacy[+k] } : {}) })) });
  const preview = async () => {
    setErr(""); setOk("");
    try { setCheck(await api("POST", `/api/exports/${exp.id}/publish/preview`, body())); } catch (e) { setErr((e as ApiError).message); }
  };
  const go = async () => {
    setErr(""); setOk("");
    const b = body();
    const names = b.targets.map((t) => { const a = targets?.platforms.flatMap((p) => p.accounts.map((x) => ({ ...x, platform: p.platform, mode: p.mode }))).find((x) => x.id === t.account_id)!; return `${PLATFORM_NAME[a.platform]} · ${a.label}${a.mode === "dry_run" ? " (DRY RUN)" : ""}`; });
    const pub = b.targets.some((t) => (t.privacy || targets?.platforms.find((p) => p.platform === "youtube")?.default_privacy) === "public" && targets?.platforms.find((p) => p.accounts.some((a) => a.id === t.account_id))?.platform === "youtube");
    if (!window.confirm(`Publish “${exp.title}” to:\n\n${names.join("\n")}\n\n${pub ? "⚠ The YouTube video will be PUBLIC immediately.\n\n" : ""}This cannot be undone from ClipCast.`)) return;
    try { const r = await api<{ items: Publication[] }>("POST", `/api/exports/${exp.id}/publish`, b); setOk(r.items.some((i) => i.deduplicated) ? "Some targets were already published or in progress; nothing was duplicated." : "Queued."); setSel({}); setCheck(null); load(); }
    catch (e) { setErr((e as ApiError).message); }
  };
  const act = async (p: Publication, what: string, payload?: any) => {
    setErr(""); setOk("");
    try { await api("POST", `/api/publications/${p.id}/${what}`, payload); load(); } catch (e) { setErr((e as ApiError).message); }
  };
  const resolve = (p: Publication) => {
    const a = window.prompt("First check the account on the platform.\n\nType:\n  published  – the post IS there (you will enter its URL)\n  retry      – it is NOT there, try again (may duplicate if you are wrong)\n  discard    – forget this attempt", "");
    if (a === "published") { const url = window.prompt("URL of the post on the platform:"); if (url) act(p, "resolve", { action: "mark_published", external_url: url }); }
    else if (a === "retry") { if (window.confirm("Retry may create a duplicate if the first attempt actually posted. Continue?")) act(p, "resolve", { action: "retry_anyway", confirm: true }); }
    else if (a === "discard") act(p, "resolve", { action: "discard", note: window.prompt("Reason (optional):") || "" });
  };

  if (exp.review_state !== "approved" && !pubs.length) return <div className="panel"><h3>5 · Publish</h3><div className="muted">Publishing becomes available after the export is approved.</div></div>;
  return (
    <div className="panel">
      <h3>5 · Publish</h3>
      {err && <div className="error">{err}</div>}{ok && <div className="okbox">{ok}</div>}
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
                  <label key={a.id} className="checklist" style={{ opacity: blocked ? 0.5 : 1 }}>
                    <input type="checkbox" disabled={blocked} checked={!!sel[a.id]} onChange={(e) => setSel({ ...sel, [a.id]: e.target.checked })} />
                    {a.label}{a.external_name ? ` (${a.external_name})` : ""}
                    {a.credential_status !== "ok" && <span className="badge bad" style={{ marginLeft: 6 }}>{a.credential_status === "expiring" ? "token expiring" : "needs reconnecting"}</span>}
                    {p.platform === "youtube" && sel[a.id] && (
                      <select style={{ marginLeft: 8, width: "auto" }} value={privacy[a.id] || a.privacy || "private"} onChange={(e) => setPrivacy({ ...privacy, [a.id]: e.target.value })}>
                        <option value="private">private</option><option value="unlisted">unlisted</option><option value="public">PUBLIC</option></select>)}
                  </label>
                );
              })}
            </div>
          ))}
          <p><button onClick={preview} disabled={!Object.values(sel).some(Boolean)}>Check</button> <button className="primary" onClick={go} disabled={!Object.values(sel).some(Boolean)}>Publish</button></p>
          {check && (
            <div className={check.ok ? "okbox" : "error"}>
              {check.problems.map((p: any, i: number) => <div key={i}>✘ {p.message}</div>)}
              {check.targets.map((t: any) => <div key={t.account_id} className="small"><b>{PLATFORM_NAME[t.platform] || t.label}</b> [{t.mode}] will send: <span className="mono">{JSON.stringify(t.metadata).slice(0, 400)}</span>{t.warnings.map((w: string, i: number) => <div key={i}>⚠ {w}</div>)}</div>)}
            </div>
          )}
        </div>
      )}
      {!canPublish && exp.review_state === "approved" && <div className="muted small">Only the social media team (approver) or an administrator can publish.</div>}
      {pubs.length > 0 && (
        <table className="grid" style={{ marginTop: 10 }}><thead><tr><th>Where</th><th>Status</th><th>Result</th><th></th></tr></thead><tbody>
          {pubs.map((p) => (
            <tr key={p.id}>
              <td>{PLATFORM_NAME[p.platform]}<div className="muted small">{p.account_label}{p.mode === "dry_run" ? " · dry run" : ""}</div></td>
              <td><span className={`badge ${BADGE[p.state]}`}>{LABEL[p.state]}</span>
                {p.state === "waiting" && p.next_run_at && <div className="muted small">next try {fmtDate(p.next_run_at)}</div>}
                {p.state === "queued" && p.attempts > 0 && <div className="muted small">attempt {p.attempts}, resuming…</div>}</td>
              <td className="small">{p.external_url ? <a href={p.external_url} target="_blank" rel="noreferrer">{p.external_url}</a> : p.last_error}
                {p.state === "needs_attention" && <div className="error small">The result is uncertain. Check the platform before doing anything: ClipCast will not retry on its own.</div>}
                {p.warnings.map((w, i) => <div key={i} className="muted">{w}</div>)}</td>
              <td className="actions">
                {canPublish && ["failed"].includes(p.state) && <button onClick={() => act(p, "retry")}>Retry</button>}
                {canPublish && p.state === "waiting" && <button onClick={() => act(p, "retry")}>Retry now</button>}
                {canPublish && ["queued", "waiting"].includes(p.state) && <button onClick={() => act(p, "cancel")}>Cancel</button>}
                {user?.role === "admin" && ["needs_attention", "published"].includes(p.state) && <button onClick={() => resolve(p)}>Resolve…</button>}
              </td>
            </tr>
          ))}
        </tbody></table>
      )}
    </div>
  );
}
