import { useEffect, useState } from "react";
import { OkToast } from "../components/Feedback";
import { EmptyState, PageSkel } from "../components/States";
import { useDialog } from "../components/Feedback";
import { api, ALL_ROLES, fmtDate, LicenseInfo, Recording, Role, upload } from "../api";
import PageHead from "../components/PageHead";

type Tab = "status" | "users" | "branding" | "publishing" | "licence" | "jobs" | "audit";

export default function Admin() {
  const [tab, setTab] = useState<Tab>((new URLSearchParams(window.location.search).get("tab") as Tab) || "status");
  return (
    <div>
      <PageHead title="Administration" sub="Users, branding, publishing and licence." />
      <div className="tabs">
        {(["status", "users", "branding", "publishing", "licence", "jobs", "audit"] as Tab[]).map((t) => <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>{t === "status" ? "System status" : t === "users" ? "Users" : t === "branding" ? "Branding" : t === "publishing" ? "Publishing" : t === "licence" ? "Licence" : t === "jobs" ? "Jobs" : "Audit log"}</button>)}
      </div>
      {tab === "status" && <Status />}
      {tab === "users" && <Users />}
      {tab === "branding" && <Branding />}
      {tab === "publishing" && <Publishing />}
      {tab === "licence" && <Licence />}
      {tab === "jobs" && <Jobs />}
      {tab === "audit" && <Audit />}
    </div>
  );
}

function Status() {
  const [s, setS] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => api("GET", "/api/admin/status").then(setS).catch((e) => setErr(e.message));
    load(); const iv = setInterval(load, 5000); return () => clearInterval(iv);
  }, []);
  if (err) return <div className="error" role="alert">{err}</div>;
  if (!s) return <PageSkel />;
  const Dot = ({ ok }: { ok: boolean }) => <span className={`dot ${ok ? "ok" : "bad"}`} />;
  return (
    <div className="cards">
      <div className="card"><h3><Dot ok={!!s.nas?.ok} /> NAS</h3>
        <div>{s.nas?.ok ? "Reachable (read-only)" : <b className="err">Unreachable: {s.nas?.error}</b>}</div>
        <div className="muted small">Checked {fmtDate(s.nas?.updated_at)}</div>
        <button onClick={() => api("POST", "/api/admin/scan")}>Scan now</button></div>
      <div className="card"><h3><Dot ok={!!s.disk?.ok} /> Local storage</h3>
        <div>{s.disk ? `${s.disk.free_gb} GB free of ${s.disk.total_gb} GB` : "n/a"}</div>
        <div className="muted small">New work is refused below {s.disk?.min_free_gb} GB free.</div></div>
      <div className="card"><h3>Recordings</h3>
        {Object.entries(s.recordings).map(([k, v]) => <div key={k}>{k}: <b>{String(v)}</b></div>)}
        <div className="muted small">Proxies: {Object.entries(s.proxies).map(([k, v]) => `${k} ${v}`).join(" · ") || "none"}</div></div>
      <div className="card"><h3>Queue (last 7 days)</h3>
        {Object.entries(s.jobs).map(([k, v]) => <div key={k}>{k}: <b>{String(v)}</b></div>)}
        {!Object.keys(s.jobs).length && <div className="muted">empty</div>}</div>
      <div className="card"><h3>Workers</h3>
        {s.workers.map((w: any) => <div key={w.id}><Dot ok={w.alive} /> {w.id} <span className="muted small">{w.info?.threads} threads · {w.info?.free_gb} GB free</span></div>)}
        {!s.workers.length && <div className="error" role="alert">No worker has reported. Exports will not run.</div>}
        <div className="muted small">Indexer last scan: {s.indexer ? `${fmtDate(s.indexer.updated_at)} (seen ${s.indexer.seen})` : "never"}</div></div>
      <div className="card"><h3>Settings in effect</h3>
        {Object.entries(s.settings).map(([k, v]) => <div key={k} className="small">{k}: <b>{String(v)}</b></div>)}
        <div className="muted small">v{s.version}</div></div>
    </div>
  );
}

function Users() {
  const [rows, setRows] = useState<any[]>([]);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [f, setF] = useState({ username: "", display_name: "", password: "", roles: ["editor"] as Role[] });
  const load = () => api("GET", "/api/admin/users").then((d: any) => setRows(d.items)).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const create = async () => {
    setErr(""); setOk("");
    try { await api("POST", "/api/admin/users", f); setOk(`User ${f.username} created. They must change the password at first sign-in.`); setF({ username: "", display_name: "", password: "", roles: ["editor"] }); load(); }
    catch (e: any) { setErr(e.message); }
  };
  const toggle = (u: any, r: Role) => {
    const has = u.roles.includes(r);
    const next = has ? u.roles.filter((x: Role) => x !== r) : [...u.roles, r];
    if (next.length === 0) { setErr("A user needs at least one role."); return; }
    patch(u.id, { roles: next });
  };
  const patch = async (id: number, body: any) => { setErr(""); try { await api("PATCH", `/api/admin/users/${id}`, body); load(); } catch (e: any) { setErr(e.message); } };
  return (
    <div>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      <table className="grid"><thead><tr><th scope="col">User</th><th scope="col">Name</th><th scope="col">Roles</th><th scope="col">Active</th><th scope="col">Last sign-in</th><th scope="col"></th></tr></thead>
        <tbody>{rows.map((u) => (
          <tr key={u.id}><td className="mono">{u.username}</td><td>{u.display_name}</td>
            <td>{ALL_ROLES.map((r) => <label key={r} style={{ marginRight: 10, whiteSpace: "nowrap" }}><input type="checkbox" checked={u.roles.includes(r)} onChange={() => toggle(u, r)} /> {r}</label>)}</td>
            <td>{u.is_active ? "yes" : <b className="err">disabled</b>}</td><td>{fmtDate(u.last_login_at)}</td>
            <td className="actions"><button onClick={() => patch(u.id, { is_active: !u.is_active })}>{u.is_active ? "Disable" : "Enable"}</button>{" "}
              <button onClick={() => { const p = prompt(`New temporary password for ${u.username} (12+ chars, upper/lower, digit):`); if (p) patch(u.id, { password: p }); }}>Reset password</button></td></tr>
        ))}</tbody></table>
      <h3>Add user</h3>
      <div className="filters">
        <input placeholder="username" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
        <input placeholder="display name" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} />
        <input placeholder="temporary password" type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        {ALL_ROLES.map((r) => <label key={r} style={{ marginRight: 10, whiteSpace: "nowrap" }}><input type="checkbox" checked={f.roles.includes(r)} onChange={() => setF({ ...f, roles: f.roles.includes(r) ? f.roles.filter((x) => x !== r) : [...f.roles, r] })} /> {r}</label>)}
        <button className="primary" onClick={create} disabled={!f.username || !f.password || f.roles.length === 0}>Create</button>
      </div>
    </div>
  );
}

function Jobs() {
  const [rows, setRows] = useState<any[]>([]);
  const [state, setState] = useState("");
  const [err, setErr] = useState("");
  const load = () => api("GET", `/api/jobs?limit=100${state ? "&state=" + state : ""}`).then((d: any) => setRows(d.items)).catch((e) => setErr(e.message));
  useEffect(() => { load(); const iv = setInterval(load, 4000); return () => clearInterval(iv); }, [state]); // eslint-disable-line
  const act = async (id: number, w: string) => { try { await api("POST", `/api/jobs/${id}/${w}`); load(); } catch (e: any) { setErr(e.message); } };
  return (
    <div>
      <div className="filters"><select value={state} onChange={(e) => setState(e.target.value)}><option value="">all states</option>{["queued", "running", "succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</select></div>
      {err && <div className="error" role="alert">{err}</div>}
      <table className="grid"><thead><tr><th scope="col">#</th><th scope="col">Type</th><th scope="col">State</th><th scope="col">Progress</th><th scope="col">Attempts</th><th scope="col">Created</th><th scope="col">Error</th><th scope="col"></th></tr></thead>
        <tbody>{rows.map((j) => (
          <tr key={j.id}><td>{j.id}</td><td>{j.type}</td><td><span className={`badge ${j.state === "succeeded" ? "ok" : j.state === "failed" ? "bad" : j.state === "cancelled" ? "muted" : "warn"}`}>{j.state}</span></td>
            <td>{Math.round((j.progress || 0) * 100)}%</td><td>{j.attempts}/{j.max_attempts}</td><td>{fmtDate(j.created_at)}</td><td className="small">{(j.error || "").slice(0, 100)}</td>
            <td className="actions">{(j.state === "queued" || j.state === "running") && <button onClick={() => act(j.id, "cancel")}>Cancel</button>}{(j.state === "failed" || j.state === "cancelled") && <button onClick={() => act(j.id, "retry")}>Retry</button>}</td></tr>
        ))}</tbody></table>
    </div>
  );
}

function Audit() {
  const [rows, setRows] = useState<any[]>([]);
  const [action, setAction] = useState(""), [user, setUser] = useState("");
  useEffect(() => {
    const p = new URLSearchParams({ limit: "200" });
    if (action) p.set("action", action);
    if (user) p.set("username", user);
    api("GET", `/api/admin/audit?${p}`).then((d: any) => setRows(d.items));
  }, [action, user]);
  return (
    <div>
      <div className="filters"><input placeholder="action prefix, e.g. export." value={action} onChange={(e) => setAction(e.target.value)} /><input placeholder="username" value={user} onChange={(e) => setUser(e.target.value)} /></div>
      <table className="grid"><thead><tr><th scope="col">When</th><th scope="col">User</th><th scope="col">Action</th><th scope="col">Target</th><th scope="col">Details</th><th scope="col">IP</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id}><td>{fmtDate(r.at)}</td><td>{r.username || "system"}</td><td className="mono">{r.action}</td><td>{r.target_type ? `${r.target_type} ${r.target_id}` : ""}</td><td className="small mono">{JSON.stringify(r.detail)}</td><td>{r.ip}</td></tr>)}</tbody></table>
    </div>
  );
}

const POS = ["top-left", "top-right", "bottom-left", "bottom-right"];
const LTPOS = ["bottom-left", "bottom-center", "top-left"];

function Branding() {
  const [assets, setAssets] = useState<any[]>([]), [tpls, setTpls] = useState<any[]>([]), [recs, setRecs] = useState<Recording[]>([]);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [up, setUp] = useState({ kind: "logo", name: "" });
  const [editing, setEditing] = useState<any | null>(null);
  const [prev, setPrev] = useState<{ url: string; preset: string; tid: number } | null>(null);
  const [prevRec, setPrevRec] = useState<number | "">("");
  const [prevPos, setPrevPos] = useState(0.5);
  const [prevText, setPrevText] = useState("முதலமைச்சர் செய்தியாளர் சந்திப்பு  |  Chief Minister press meet");
  const load = () => {
    api("GET", "/api/admin/branding/assets").then((d: any) => setAssets(d.items)).catch((e) => setErr(e.message));
    api("GET", "/api/admin/branding/templates").then((d: any) => setTpls(d.items)).catch((e) => setErr(e.message));
  };
  useEffect(() => { load(); api<{ items: Recording[] }>("GET", "/api/recordings?limit=20").then((d) => { setRecs(d.items); if (d.items[0]) setPrevRec(d.items[0].id); }); }, []);

  const doUpload = async (f: File) => {
    setErr(""); setOk("");
    try { const fd = new FormData(); fd.append("kind", up.kind); fd.append("name", up.name); fd.append("file", f); await upload("/api/admin/branding/assets", fd); setOk(`${up.kind} “${up.name}” uploaded.`); setUp({ ...up, name: "" }); load(); }
    catch (e: any) { setErr(e.message); }
  };
  const delAsset = async (id: number) => { setErr(""); try { await api("DELETE", `/api/admin/branding/assets/${id}`); load(); } catch (e: any) { setErr(e.message); } };
  const blank = () => ({ id: null, name: "", description: "", is_default: false, config: { logo: null, intro: {}, outro: {}, lower_third: { enabled: true, start_s: 1, duration_s: 5, position: "bottom-left", font_size_pct: 4.2, text_color: "#ffffff", box_color: "#c8102e", box_opacity: 0.88, accent_color: "#ffffff" } } });
  const save = async () => {
    setErr(""); setOk("");
    const t = editing; const cfg = JSON.parse(JSON.stringify(t.config));
    if (!cfg.logo?.asset_id) delete cfg.logo;
    for (const k of ["intro", "outro"]) { for (const p of ["landscape", "vertical"]) if (!cfg[k]?.[p]) delete cfg[k]?.[p]; if (!Object.keys(cfg[k] || {}).length) delete cfg[k]; }
    if (!cfg.lower_third?.enabled) delete cfg.lower_third;
    const body = { name: t.name, description: t.description, is_default: t.is_default, config: cfg };
    try { if (t.id) await api("PUT", `/api/admin/branding/templates/${t.id}`, body); else await api("POST", "/api/admin/branding/templates", body); setOk("Template saved."); setEditing(null); load(); }
    catch (e: any) { setErr(e.message); }
  };
  const preview = async (tid: number, preset: string, pos = prevPos) => {
    setErr("");
    try {
      const r = await fetch(`/api/admin/branding/templates/${tid}/preview`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRF-Token": (await api<any>("GET", "/api/auth/me")).csrf_token }, body: JSON.stringify({ preset, recording_id: prevRec, text: prevText, pos }) });
      if (!r.ok) throw new Error((await r.json()).detail || "preview failed");
      const blob = await r.blob();
      setPrev((old) => { if (old) URL.revokeObjectURL(old.url); return { url: URL.createObjectURL(blob), preset, tid }; });
    } catch (e: any) { setErr(e.message); }
  };
  useEffect(() => {
    if (!prev) return;
    const t = setTimeout(() => preview(prev.tid, prev.preset, prevPos), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prevPos]);
  const logos = assets.filter((a) => a.kind === "logo"), intros = assets.filter((a) => a.kind === "intro"), outros = assets.filter((a) => a.kind === "outro");
  const cfg = editing?.config, lt = cfg?.lower_third || {};
  const setCfg = (path: string[], v: any) => { const c = JSON.parse(JSON.stringify(editing)); let o = c.config; path.slice(0, -1).forEach((k) => { o[k] = o[k] || {}; o = o[k]; }); o[path[path.length - 1]] = v; setEditing(c); };

  return (
    <div>
      <p className="muted">Branding is optional for every export. Editors choose a template (or none) when they export. Logos are PNG with transparency; intro/outro are short MP4/MOV clips (max 30 s). Provide separate 9:16 versions for vertical exports; if none is set, vertical exports get no intro/outro.</p>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      <h3>Assets</h3>
      <div className="filters">
        <select value={up.kind} onChange={(e) => setUp({ ...up, kind: e.target.value })}><option value="logo">Logo (PNG)</option><option value="intro">Intro (video)</option><option value="outro">Outro (video)</option></select>
        <input placeholder="asset name" value={up.name} onChange={(e) => setUp({ ...up, name: e.target.value })} />
        <input type="file" disabled={!up.name} onChange={(e) => e.target.files?.[0] && doUpload(e.target.files[0])} />
      </div>
      <table className="grid"><thead><tr><th scope="col">Name</th><th scope="col">Kind</th><th scope="col">Details</th><th scope="col"></th></tr></thead><tbody>
        {assets.map((a) => (<tr key={a.id}><td>{a.kind === "logo" && <img className="mini" src={`/api/admin/branding/assets/${a.id}/file`} alt="" style={{ background: "#555" }} />}{a.name}</td><td>{a.kind}</td>
          <td className="small">{a.width}×{a.height}{a.duration_s ? ` · ${a.duration_s.toFixed(1)} s · ${a.has_audio ? "audio" : "silent"}` : ""}</td><td><button onClick={() => delAsset(a.id)}>Delete</button></td></tr>))}
        {!assets.length && <tr><td colSpan={4}><EmptyState icon="exports" title="No assets yet" hint="Upload a logo or graphic to use in branding templates." /></td></tr>}</tbody></table>
      <h3>Templates</h3>
      <p><button onClick={() => setEditing(blank())}>New template</button></p>
      <table className="grid"><thead><tr><th scope="col">Name</th><th scope="col">Contents</th><th scope="col">Preview</th><th scope="col"></th></tr></thead><tbody>
        {tpls.map((t) => (<tr key={t.id}><td>{t.name}{t.is_default && <span className="badge ok" style={{ marginLeft: 6 }}>default</span>}<div className="muted small">v{t.version} · {t.description}</div></td>
          <td className="small">{[t.config.logo && "logo", t.config.intro && "intro", t.config.outro && "outro", t.config.lower_third && "lower-third"].filter(Boolean).join(", ")}</td>
          <td className="actions"><button onClick={() => preview(t.id, "landscape")}>16:9</button> <button onClick={() => preview(t.id, "vertical")}>9:16</button></td>
          <td className="actions"><button onClick={() => setEditing(JSON.parse(JSON.stringify(t)))}>Edit</button> <button onClick={async () => { await api("DELETE", `/api/admin/branding/templates/${t.id}`); load(); }}>Delete</button></td></tr>))}
        {!tpls.length && <tr><td colSpan={4}><EmptyState icon="reframe" title="No templates yet" hint="Editors will export without branding until you add one." /></td></tr>}</tbody></table>
      <div className="filters"><label>Preview frame from <select value={prevRec} onChange={(e) => setPrevRec(Number(e.target.value))}>{recs.map((r) => <option key={r.id} value={r.id}>{r.filename}</option>)}</select></label>
        <input style={{ minWidth: 380 }} value={prevText} onChange={(e) => setPrevText(e.target.value)} /></div>
      <div className="filters"><label style={{ flex: 1, display: "flex", alignItems: "center", gap: 8 }}>Scrub
        <input type="range" min={0} max={1} step={0.001} value={prevPos} style={{ flex: 1 }} onChange={(e) => setPrevPos(Number(e.target.value))} disabled={!prev} /></label>
        <span className="mono small muted">{Math.round(prevPos * 100)}%</span></div>
      {prev && <div><div className="muted small">Preview ({prev.preset}); intro/outro are not shown here. Drag the scrub bar to check the overlay at other points.</div><img className="tmbimg" style={{ maxHeight: prev.preset === "vertical" ? 560 : 360 }} src={prev.url} alt="template preview" /></div>}
      {editing && (
        <div className="panel">
          <h3>{editing.id ? "Edit" : "New"} template</h3>
          <div className="formgrid">
            <label>Name<input value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} /></label>
            <label>Description<input value={editing.description || ""} onChange={(e) => setEditing({ ...editing, description: e.target.value })} /></label>
            <label className="checklist"><input type="checkbox" checked={editing.is_default} onChange={(e) => setEditing({ ...editing, is_default: e.target.checked })} /> Pre-select for editors</label>
          </div>
          <h4>Logo</h4>
          <div className="formgrid">
            <label>Asset<select value={cfg.logo?.asset_id || ""} onChange={(e) => setCfg(["logo"], e.target.value ? { ...(cfg.logo || { position: "top-right", width_pct: 12, margin_pct: 3, opacity: 1 }), asset_id: Number(e.target.value) } : null)}><option value="">none</option>{logos.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
            {cfg.logo && <>
              <label>Position<select value={cfg.logo.position} onChange={(e) => setCfg(["logo", "position"], e.target.value)}>{POS.map((p) => <option key={p}>{p}</option>)}</select></label>
              <label>Width % of frame<input type="number" value={cfg.logo.width_pct} onChange={(e) => setCfg(["logo", "width_pct"], +e.target.value)} /></label>
              <label>Margin %<input type="number" value={cfg.logo.margin_pct} onChange={(e) => setCfg(["logo", "margin_pct"], +e.target.value)} /></label>
              <label>Opacity (0.1–1)<input type="number" step="0.1" value={cfg.logo.opacity} onChange={(e) => setCfg(["logo", "opacity"], +e.target.value)} /></label></>}
          </div>
          <h4>Intro / outro</h4>
          <div className="formgrid">
            {(["intro", "outro"] as const).flatMap((k) => (["landscape", "vertical"] as const).map((p) => (
              <label key={k + p}>{k} · {p === "landscape" ? "16:9" : "9:16"}<select value={cfg[k]?.[p] || ""} onChange={(e) => setCfg([k, p], e.target.value ? Number(e.target.value) : null)}><option value="">none</option>{(k === "intro" ? intros : outros).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>)))}
          </div>
          <h4>Lower-third title (text is typed per export; Tamil and English supported)</h4>
          <label className="checklist"><input type="checkbox" checked={!!lt.enabled} onChange={(e) => setCfg(["lower_third"], { ...lt, enabled: e.target.checked })} /> Enable</label>
          {lt.enabled && <div className="formgrid">
            <label>Appears at (s)<input type="number" value={lt.start_s} onChange={(e) => setCfg(["lower_third", "start_s"], +e.target.value)} /></label>
            <label>Shown for (s)<input type="number" value={lt.duration_s} onChange={(e) => setCfg(["lower_third", "duration_s"], +e.target.value)} /></label>
            <label>Position<select value={lt.position} onChange={(e) => setCfg(["lower_third", "position"], e.target.value)}>{LTPOS.map((p) => <option key={p}>{p}</option>)}</select></label>
            <label>Font size % of height<input type="number" step="0.2" value={lt.font_size_pct} onChange={(e) => setCfg(["lower_third", "font_size_pct"], +e.target.value)} /></label>
            <label>Text colour<input type="color" value={lt.text_color} onChange={(e) => setCfg(["lower_third", "text_color"], e.target.value)} /></label>
            <label>Box colour<input type="color" value={lt.box_color} onChange={(e) => setCfg(["lower_third", "box_color"], e.target.value)} /></label>
            <label>Box opacity<input type="number" step="0.05" value={lt.box_opacity} onChange={(e) => setCfg(["lower_third", "box_opacity"], +e.target.value)} /></label>
            <label>Accent colour<input type="color" value={lt.accent_color} onChange={(e) => setCfg(["lower_third", "accent_color"], e.target.value)} /></label></div>}
          <p><button className="primary" disabled={!editing.name} onClick={save}>Save template</button> <button onClick={() => setEditing(null)}>Cancel</button></p>
        </div>
      )}
    </div>
  );
}

const PNAME: Record<string, string> = { youtube: "YouTube", facebook: "Facebook Reels", instagram: "Instagram Reels", x: "X" };

function SocialIcon({ platform, size = 20 }: { platform: "youtube" | "facebook" | "instagram" | "x"; size?: number }) {
  if (platform === "youtube") return (
    <span className="social-icon" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 24 24">
        <rect x="2" y="5" width="20" height="14" rx="4" fill="#ff0000" />
        <path d="M10 9l5 3-5 3V9z" fill="#fff" />
      </svg>
    </span>
  );
  if (platform === "facebook") return (
    <span className="social-icon" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 24 24">
        <circle cx="12" cy="12" r="10" fill="#1877f2" />
        <path d="M13.6 21v-8h2.7l.4-3h-3.1V8.1c0-.9.3-1.5 1.6-1.5h1.7V3.9c-.3-.1-1.3-.2-2.5-.2-2.5 0-4.2 1.5-4.2 4.3V10H7.5v3h2.7v8h3.4z" fill="#fff" />
      </svg>
    </span>
  );
  if (platform === "instagram") return (
    <span className="social-icon" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
        <defs>
          <linearGradient id="instagram-gradient" x1="4" y1="20" x2="20" y2="4" gradientUnits="userSpaceOnUse">
            <stop stopColor="#ffd600" />
            <stop offset=".5" stopColor="#ff0069" />
            <stop offset="1" stopColor="#7638fa" />
          </linearGradient>
        </defs>
        <rect x="3" y="3" width="18" height="18" rx="5" stroke="url(#instagram-gradient)" strokeWidth="2" />
        <circle cx="12" cy="12" r="4" stroke="url(#instagram-gradient)" strokeWidth="2" />
        <circle cx="17.5" cy="6.5" r="1" fill="#7638fa" />
      </svg>
    </span>
  );
  return (
    <span className="social-icon" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor">
        <path d="M18.9 2H22l-6.8 7.8L23.2 22h-6.3l-4.9-6.5L6.4 22H3.2l7.3-8.4L2.9 2h6.5l4.4 5.9L18.9 2zm-1.1 18h1.7L8.4 3.9H6.6L17.8 20z" />
      </svg>
    </span>
  );
}

function Publishing() {
  const [st, setSt] = useState<any>(null);
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [cfg, setCfg] = useState<Record<string, Record<string, any>>>({});
  const [pages, setPages] = useState<any[] | null>(null);
  const [manual, setManual] = useState({ platform: "youtube", label: "", external_id: "", access_token: "", refresh_token: "" });
  const qs = new URLSearchParams(window.location.search);
  const load = () => api("GET", "/api/admin/publishing/state").then((d: any) => setSt(d)).catch((e) => setErr(e.message));
  useEffect(() => {
    load();
    const o = qs.get("oauth");
    if (o === "ok") setOk("Account connected.");
    if (o === "error") setErr("Connection failed: " + (qs.get("msg") || "unknown error"));
    if (o === "select" && qs.get("state")) api("GET", `/api/admin/publishing/oauth/meta/pending/${qs.get("state")}`).then((d: any) => setPages(d.pages)).catch((e) => setErr(e.message));
    // eslint-disable-next-line
  }, []);
  const dlg = useDialog();
  const run = async (f: () => Promise<any>, msg?: string) => { setErr(""); setOk(""); try { await f(); if (msg) setOk(msg); load(); } catch (e: any) { setErr(e.message); } };
  const connect = (family: string) => run(async () => { const r = await api<{ url: string }>("POST", `/api/admin/publishing/oauth/${family}/start`); window.location.href = r.url; });
  if (!st) return err ? <div className="error" role="alert">{err}</div> : <PageSkel />;
  const cur = (p: any, k: string) => (cfg[p.platform]?.[k] !== undefined ? cfg[p.platform][k] : p.config[k] !== undefined ? p.config[k] : p.defaults[k]);
  const setC = (p: any, k: string, v: any) => setCfg({ ...cfg, [p.platform]: { ...(cfg[p.platform] || {}), [k]: v } });
  const needs = st.publications || {};
  return (
    <div>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      <div className="panel">
        <h3>Master switch</h3>
        <label className="checklist"><input type="checkbox" checked={st.enabled} onChange={(e) => run(() => api("PUT", "/api/admin/publishing/global", { enabled: e.target.checked }), e.target.checked ? "Publishing is ON." : "Publishing is OFF: nothing will be sent, queued work waits.")} /> <b>Publishing enabled</b> <span className="muted small">(everything starts OFF; each platform below has its own mode)</span></label>
        {!st.encryption_key_configured && <div className="error" role="alert">AIRCAST_TOKEN_ENC_KEY is not set: accounts cannot be connected until it is (see docs/PUBLISHING.md).</div>}
        <div className="muted small">Needs attention now: {Object.entries(needs).map(([k, v]) => `${k} ${v}`).join(" · ") || "nothing"}.</div>
      </div>
      <h3>Platforms</h3>
      <table className="grid"><thead><tr><th scope="col">Platform</th><th scope="col">Mode</th><th scope="col">Limits and defaults (editable; rules change, check each platform's current documentation)</th><th scope="col"></th></tr></thead><tbody>
        {st.platforms.map((p: any) => (
          <tr key={p.platform}><td><span className="platform-name">{p.platform === "x" ? <SocialIcon platform="x" /> : p.platform === "youtube" ? <SocialIcon platform="youtube" /> : p.platform === "facebook" ? <SocialIcon platform="facebook" /> : <SocialIcon platform="instagram" />}<b>{PNAME[p.platform]}</b></span></td>
            <td><select value={cfg[p.platform]?.__mode ?? p.mode} onChange={(e) => setC(p, "__mode", e.target.value)}><option value="off">off</option><option value="dry_run">dry run (checks only, sends nothing)</option><option value="live">live</option></select></td>
            <td><div className="formgrid">{Object.keys(p.defaults).map((k) => {
              const d = p.defaults[k], v = cur(p, k);
              return (<label key={k} className="small">{k.replace(/_/g, " ")}
                {typeof d === "boolean" ? <input type="checkbox" checked={!!v} onChange={(e) => setC(p, k, e.target.checked)} style={{ width: "auto" }} />
                  : k === "privacy" ? <select value={v} onChange={(e) => setC(p, k, e.target.value)}><option>private</option><option>unlisted</option><option>public</option></select>
                    : <input type={typeof d === "number" ? "number" : "text"} value={v} onChange={(e) => setC(p, k, typeof d === "number" ? Number(e.target.value) : e.target.value)} />}</label>);
            })}</div></td>
            <td><button className="primary" onClick={() => { const { __mode, ...rest } = cfg[p.platform] || {}; run(() => api("PUT", `/api/admin/publishing/platforms/${p.platform}`, { mode: __mode ?? p.mode, config: { ...p.config, ...rest } }), `${PNAME[p.platform]} saved.`); }}>Save</button></td></tr>))}
      </tbody></table>
      <h3>Accounts</h3>
      <div className="filters">
        <button onClick={() => connect("youtube")} disabled={!st.oauth_clients.youtube}><SocialIcon platform="youtube" />Connect YouTube</button>
        <button onClick={() => connect("meta")} disabled={!st.oauth_clients.meta}><span className="social-icon-list"><SocialIcon platform="facebook" /><SocialIcon platform="instagram" /></span>Connect Facebook / Instagram</button>
        <button onClick={() => connect("x")} disabled={!st.oauth_clients.x}><SocialIcon platform="x" />Connect X</button>
        <span className="muted small">Redirect URIs to register with each provider: {Object.values(st.redirect_uris).join("  ·  ")}</span>
      </div>
      <table className="grid"><thead><tr><th scope="col">Platform</th><th scope="col">Account</th><th scope="col">Credentials</th><th scope="col">Enabled</th><th scope="col"></th></tr></thead><tbody>
        {st.accounts.map((a: any) => (
          <tr key={a.id}><td>{PNAME[a.platform]}</td><td><b>{a.label}</b><div className="muted small">{a.external_name} · id {a.external_id}</div></td>
            <td><span className={`badge ${a.credential_status === "ok" ? "ok" : a.credential_status === "expiring" ? "warn" : "bad"}`}>{a.credential_status}</span>
              <div className="muted small">{a.token_expires_at ? `expires ${fmtDate(a.token_expires_at)}` : "no expiry recorded"} · {a.status_detail}</div></td>
            <td><input type="checkbox" checked={a.enabled} onChange={(e) => run(() => api("PATCH", `/api/admin/publishing/accounts/${a.id}`, { enabled: e.target.checked }))} style={{ width: "auto" }} /></td>
            <td className="actions">
              <button onClick={() => run(async () => { const r: any = await api("POST", `/api/admin/publishing/accounts/${a.id}/test`); if (!r.ok) throw new Error(r.error); setOk(`Connection OK: ${r.name}`); })}>Test</button>{" "}
              <button onClick={async () => { const t = await dlg.prompt({ title: `Replace token for ${a.label}`, label: "New access token", type: "password", body: "It is stored encrypted and never shown again.", required: true, confirmText: "Replace" }); if (t) run(() => api("PUT", `/api/admin/publishing/accounts/${a.id}/credentials`, { access_token: t }), "Credentials replaced."); }}>Replace token</button>{" "}
              <button onClick={async () => { if (await dlg.confirm({ title: `Remove ${a.label}?`, body: "Stored credentials are erased. Also revoke the app's access in the platform's own security settings.", confirmText: "Remove account", tone: "danger" })) run(() => api("DELETE", `/api/admin/publishing/accounts/${a.id}`)); }}>Remove</button></td></tr>))}
        {!st.accounts.length && <tr><td colSpan={5}><EmptyState icon="send" title="No accounts connected" hint="Add a YouTube, Facebook, Instagram or X account to start publishing." /></td></tr>}</tbody></table>
      {pages && (
        <div className="panel"><h3>Choose the Facebook Page</h3>
          {pages.map((pg) => <div key={pg.id}><button onClick={() => run(async () => { await api("POST", "/api/admin/publishing/oauth/meta/select", { state: qs.get("state"), page_id: pg.id, connect_instagram: true }); setPages(null); }, "Connected.")}>{pg.name}{pg.instagram ? ` + Instagram @${pg.instagram}` : " (no Instagram account linked)"}</button></div>)}
        </div>)}
      <details><summary>Add an account by pasting tokens (when the browser connection is not possible)</summary>
        <div className="filters" style={{ marginTop: 8 }}>
          <select value={manual.platform} onChange={(e) => setManual({ ...manual, platform: e.target.value })}>{Object.keys(PNAME).map((k) => <option key={k} value={k}>{PNAME[k]}</option>)}</select>
          <input placeholder="label" value={manual.label} onChange={(e) => setManual({ ...manual, label: e.target.value })} />
          <input placeholder="channel / page / user id" value={manual.external_id} onChange={(e) => setManual({ ...manual, external_id: e.target.value })} />
          <input type="password" placeholder="access token" value={manual.access_token} onChange={(e) => setManual({ ...manual, access_token: e.target.value })} />
          <input type="password" placeholder="refresh token (optional)" value={manual.refresh_token} onChange={(e) => setManual({ ...manual, refresh_token: e.target.value })} />
          <button className="primary" onClick={() => run(() => api("POST", "/api/admin/publishing/accounts/manual", { ...manual, refresh_token: manual.refresh_token || null }), "Account added; press Test.")}>Add</button>
        </div></details>
    </div>
  );
}

function Licence() {
  const [l, setL] = useState<LicenseInfo | null>(null);
  const [text, setText] = useState(""), [err, setErr] = useState(""), [ok, setOk] = useState(""), [busy, setBusy] = useState(false);
  const load = () => api<LicenseInfo>("GET", "/api/admin/license").then(setL).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const install = async () => {
    setErr(""); setOk(""); setBusy(true);
    try { const r = await api<LicenseInfo>("PUT", "/api/admin/license", { licence: text }); setL(r); setText(""); setOk("Licence installed."); window.dispatchEvent(new Event("aircast-licence-changed")); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const pick = (f?: File) => { if (f) f.text().then(setText).catch(() => setErr("Could not read that file")); };
  const copy = (v: string) => navigator.clipboard?.writeText(v).then(() => setOk("Copied."), () => undefined);
  if (!l) return err ? <div className="muted">{err}</div> : <PageSkel />;
  const bad = l.blocking || l.state === "expired" || l.state === "invalid" || l.state === "unlicensed";
  return (
    <div>
      <h3>Licence</h3>
      {l.enforced ? <div className={bad ? "error" : l.state === "valid" ? "okbox" : "warnbox"}>{l.message} {l.clock_warning}</div>
        : <div className="muted">Licensing is not switched on in this build: nothing is enforced.</div>}
      {l.enforced && l.customer && <table className="grid"><tbody>
        <tr><td>Licensed to</td><td>{l.customer} ({l.kind})</td></tr>
        <tr><td>Expires</td><td>{l.expires} {l.days_left !== null && <span className="muted">({l.days_left >= 0 ? `${l.days_left} days left` : `${-l.days_left} days ago`}; grace {l.grace_days} days; then {l.on_expiry === "restrict" ? "new exports and publishing stop" : "warning only"})</span>}</td></tr>
        <tr><td>Users</td><td>{l.users_active}{l.max_users ? ` of ${l.max_users} allowed` : " (no limit)"}</td></tr>
        <tr><td>Licence ID</td><td className="mono">{l.licence_id}</td></tr>
      </tbody></table>}
      <h3>This installation</h3>
      <p className="muted small">To get or renew a licence, send your supplier the Install ID (and the Computer ID only if they ask for it). The licence file they send back is pasted below. Nothing is deleted when a licence ends.</p>
      <table className="grid"><tbody>
        <tr><td>Install ID</td><td className="mono">{l.install_id} <button onClick={() => copy(l.install_id || "")}>Copy</button></td></tr>
        <tr><td>Computer ID</td><td className="mono">{l.hardware_id} <button onClick={() => copy(l.hardware_id || "")}>Copy</button></td></tr>
      </tbody></table>
      <h3>Install or renew a licence</h3>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      <div className="panel formgrid">
        <label>Licence file <input type="file" accept=".aircast-licence,.json,.txt" onChange={(e) => pick(e.target.files?.[0])} /></label>
        <label>…or paste its content <textarea rows={5} className="mono" value={text} onChange={(e) => setText(e.target.value)} /></label>
        <button className="primary" disabled={busy || text.trim().length < 20} onClick={install}>Install licence</button>
      </div>
    </div>
  );
}
