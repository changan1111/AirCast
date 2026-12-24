import { useEffect, useState } from "react";
import Resizers from "./components/Resizers";
import HelpBot from "./components/HelpBot";
import { Link, NavLink, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { clearDraft, listDrafts } from "./drafts";
import { api, hasRole, LicenseInfo } from "./api";
import { useAuth } from "./auth";
import Admin from "./pages/Admin";
import Calendar from "./pages/Calendar";
import Editor from "./pages/Editor";
import ExportDetail from "./pages/ExportDetail";
import Exports from "./pages/Exports";
import Home from "./pages/Home";
import Library from "./pages/Library";
import Live from "./pages/Live";
import Monitor from "./pages/Monitor";
import MpvTokenPage from "./pages/MpvToken";
import Performance from "./pages/Performance";
import Review from "./pages/Review";
import Icon from "./components/Icons";
import { HelpButton } from "./components/Tour";
import ThemeToggle from "./components/ThemeToggle";
import { PageSkel } from "./components/States";

const initials = (n: string) => (n || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "?";

function Login() {
  const { login } = useAuth();
  const [u, setU] = useState(""), [p, setP] = useState(""), [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const [show, setShow] = useState(false), [caps, setCaps] = useState(false);
  const submit = async () => {
    setBusy(true); setErr("");
    try { await login(u, p); } catch (e: any) { setErr(e.message || "login failed"); } finally { setBusy(false); }
  };
  return (
    <div className="login">
      <aside className="login-hero">
        <img src="/aircast-logo.png" alt="AirCast" className="hero-logo" />
        <h1>From the broadcast recording to every <span>social platform</span>.</h1>
        <ul className="hero-points">
          <li><span className="ico"><Icon name="scissors" /></span><div><b>Clip</b>Mark In and Out on the original recording, frame-accurate.</div></li>
          <li><span className="ico"><Icon name="reframe" /></span><div><b>Reframe</b>16:9, 9:16, 1:1 and news layouts with a movable crop.</div></li>
          <li><span className="ico"><Icon name="send" /></span><div><b>Publish</b>Review, approve and send to YouTube, Facebook, Instagram and X.</div></li>
        </ul>
      </aside>
      <div className="login-side">
        <div className="card">
          <img src="/aircast-logo.png" alt="AirCast" className="login-logo" />
          <h2>Sign in</h2>
          <p className="muted" style={{ margin: "4px 0 12px" }}>Welcome back. Use your AirCast account.</p>
          <label>Username<input value={u} autoFocus autoComplete="username" onChange={(e) => setU(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()} /></label>
          <label>Password
            <div className="pw">
              <input type={show ? "text" : "password"} aria-label="Password" value={p} autoComplete="current-password" onChange={(e) => setP(e.target.value)} onKeyDown={(e) => { setCaps(e.getModifierState?.("CapsLock") ?? false); e.key === "Enter" && submit(); }} onKeyUp={(e) => setCaps(e.getModifierState?.("CapsLock") ?? false)} onBlur={() => setCaps(false)} />
              <button type="button" className="reveal" aria-pressed={show} onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
            </div>
          </label>
          {caps && <div className="warnline" role="status">Caps Lock is on.</div>}
          {err && <div className="error" role="alert">{err}</div>}
          <button className="primary" aria-busy={busy} disabled={busy || !u || !p} onClick={submit}>{busy ? "Signing in…" : "Sign in"}</button>
        </div>
      </div>
    </div>
  );
}

function ChangePassword({ onDone }: { onDone: () => void }) {
  const [cur, setCur] = useState(""), [n1, setN1] = useState(""), [n2, setN2] = useState(""), [err, setErr] = useState("");
  const go = async () => {
    if (n1 !== n2) { setErr("new passwords do not match"); return; }
    try { await api("POST", "/api/auth/change-password", { current_password: cur, new_password: n1 }); onDone(); }
    catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="login" style={{ gridTemplateColumns: "1fr" }}><div className="login-side"><div className="card">
      <img src="/aircast-logo.png" alt="AirCast" className="login-logo" style={{ display: "block" }} />
      <h2>Set a new password</h2>
      <p className="muted">Your administrator requires a new password before you continue (12+ characters, upper and lower case, a digit).</p>
      <label>Current password<input type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></label>
      <label>New password<input type="password" autoComplete="new-password" value={n1} onChange={(e) => setN1(e.target.value)} /></label>
      <label>Repeat new password<input type="password" autoComplete="new-password" value={n2} onChange={(e) => setN2(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} /></label>
      {err && <div className="error" role="alert">{err}</div>}
      <button className="primary" onClick={go}>Change password</button>
    </div></div></div>
  );
}

/** Red or amber number next to "Monitor" when publishing needs attention. */
function MonitorBadge() {
  const [b, setB] = useState<{ bad: number; warn: number } | null>(null);
  useEffect(() => {
    const load = () => api<{ bad: number; warn: number }>("GET", "/api/publishing/monitor/badge").then(setB).catch(() => undefined);
    load(); const iv = setInterval(load, 60000); return () => clearInterval(iv);
  }, []);
  if (!b || (!b.bad && !b.warn)) return null;
  return <span className={`pill${b.bad ? "" : " warn"}`} title={`${b.bad} problem(s), ${b.warn} warning(s)`}>{b.bad || b.warn}</span>;
}

/** Number of clips waiting for approval, shown next to "Review". */
function ReviewBadge() {
  const [n, setN] = useState(0);
  useEffect(() => {
    const load = () => api<{ items: unknown[] }>("GET", "/api/review?state=submitted").then((d) => setN(d.items.length)).catch(() => undefined);
    load(); const iv = setInterval(load, 30000); return () => clearInterval(iv);
  }, []);
  if (!n) return null;
  return <span className="pill" title={`${n} waiting for approval`}>{n}</span>;
}

/** Red number next to "Exports" for the person who made the clips: a clip was sent back, or an export failed. */
function ExportsBadge() {
  const [b, setB] = useState<{ count: number; failed: number; rejected: number } | null>(null);
  useEffect(() => {
    const load = () => api<{ count: number; failed: number; rejected: number }>("GET", "/api/exports/alerts").then(setB).catch(() => undefined);
    load(); const iv = setInterval(load, 30000); window.addEventListener("aircast-exports-changed", load);
    return () => { clearInterval(iv); window.removeEventListener("aircast-exports-changed", load); };
  }, []);
  if (!b || !b.count) return null;
  const why = [b.rejected ? `${b.rejected} rejected` : "", b.failed ? `${b.failed} failed` : ""].filter(Boolean).join(", ");
  return <span className="pill" title={`Needs you: ${why}`} aria-label={`${b.count} export${b.count > 1 ? "s" : ""} need attention: ${why}`}>{b.count}</span>;
}

function LicenseBanner({ isAdmin }: { isAdmin: boolean }) {
  const [lic, setLic] = useState<LicenseInfo | null>(null);
  useEffect(() => {
    const load = () => api<LicenseInfo>("GET", "/api/license").then(setLic).catch(() => undefined);
    load(); const iv = setInterval(load, 600000); window.addEventListener("aircast-licence-changed", load);
    return () => { clearInterval(iv); window.removeEventListener("aircast-licence-changed", load); };
  }, []);
  if (!lic || !lic.enforced || lic.state === "valid") return null;
  const bad = lic.blocking || lic.state === "expired" || lic.state === "invalid" || lic.state === "unlicensed";
  return (
    <div className={bad ? "error" : "warnbox"} style={{ margin: "0", borderRadius: 0 }}>
      <b>{bad ? "Licence: " : "Licence notice: "}</b>{lic.message} {lic.clock_warning}
      {isAdmin && <> <Link to="/admin?tab=licence">Open Admin &gt; Licence</Link></>}
    </div>
  );
}

const TITLES: [RegExp, string][] = [[/^\/$/, "Home"], [/^\/recordings/, "Recordings"], [/^\/rec\//, "Clip editor"], [/^\/live/, "Live"], [/^\/exports\/[^/]+/, "Export"], [/^\/exports/, "Exports"], [/^\/review/, "Review"], [/^\/calendar/, "Calendar"], [/^\/performance/, "Performance"], [/^\/monitor/, "Monitor"], [/^\/mpv/, "My mpv token"], [/^\/admin/, "Admin"]];
const pageTitle = (path: string) => TITLES.find(([re]) => re.test(path))?.[1] || "";

/** A fresh editor for each recording, so marks never carry over when switching from the library. */
function EditorRoute() {
  const { id } = useParams();
  return <Editor key={id} />;
}

export default function App() {
  const { user, loading, logout } = useAuth();
  const [forceDone, setForceDone] = useState(false);
  const loc = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => { setNavOpen(false); }, [loc.pathname]);
  useEffect(() => {
    if (!navOpen) return;
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") setNavOpen(false); };
    window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h);
  }, [navOpen]);
  useEffect(() => { const t = pageTitle(loc.pathname); document.title = t ? `${t} · AirCast` : "AirCast · Video Publishing"; }, [loc.pathname]);
  const [, setDraftTick] = useState(0);
  useEffect(() => {      // forget "Continue editing" for a recording that no longer exists (it left the index window)
    if (!user) return;
    listDrafts().forEach((d) => {
      api("GET", `/api/recordings/${d.id}`).catch((e: any) => { if (e && e.status === 404) { clearDraft(d.id); setDraftTick((n) => n + 1); } });
    });
  }, [user, loc.pathname]);
  const resume = listDrafts().find((d) => loc.pathname !== `/rec/${d.id}`);          // unfinished work in another recording (re-read on every page change)
  if (loading) return <div style={{ padding: 28 }}><PageSkel /></div>;
  if (!user) return <><Login /><div className="auth-theme-toggle"><ThemeToggle /></div></>;
  if (user.must_change_password && !forceDone) return <><ChangePassword onDone={() => setForceDone(true)} /><div className="auth-theme-toggle"><ThemeToggle /></div></>;
  const brand = (
    <Link to="/" className="sb-brand" aria-label="AirCast home"><img src="/aircast-mark.svg" alt="" /><span>AirCast</span></Link>
  );
  return (
    <div className={`app${navOpen ? " nav-open" : ""}`}>
      <a href="#main" className="skip">Skip to main content</a>
      <div className="mtop">
        <button className="mtop-btn" aria-label="Open menu" aria-expanded={navOpen} aria-controls="sidebar" onClick={() => setNavOpen(true)}><Icon name="menu" /></button>
        {brand}
      </div>
      {navOpen && <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />}
      <aside className="sidebar" id="sidebar" aria-label="Sidebar">
        {brand}
        <button className="sb-close" aria-label="Close menu" onClick={() => setNavOpen(false)}><Icon name="close" /></button>
        <nav className="sb-nav" aria-label="Main">
          <NavLink to="/" end title="Home"><Icon name="home" /><span className="nl">Home</span></NavLink>
          <NavLink to="/recordings" data-tour="nav-library" title="Recordings"><Icon name="library" /><span className="nl">Recordings</span></NavLink>
          {hasRole(user, "admin", "editor") && <NavLink to="/live" data-tour="nav-live" title="Live"><Icon name="live" /><span className="nl">Live</span></NavLink>}
          <div className="sb-sep" role="separator" />
          <NavLink to="/exports" data-tour="nav-exports" title="Exports"><Icon name="exports" /><span className="nl">Exports</span>{hasRole(user, "admin", "editor") && <ExportsBadge />}</NavLink>
          {hasRole(user, "admin", "approver") && <NavLink to="/review" data-tour="nav-review" title="Review"><Icon name="review" /><span className="nl">Review</span><ReviewBadge /></NavLink>}
          <NavLink to="/calendar" data-tour="nav-calendar" title="Calendar"><Icon name="calendar" /><span className="nl">Calendar</span></NavLink>
          <div className="sb-sep" role="separator" />
          <NavLink to="/performance" data-tour="nav-performance" title="Performance"><Icon name="chart" /><span className="nl">Performance</span></NavLink>
          {hasRole(user, "admin", "approver") && <NavLink to="/monitor" data-tour="nav-monitor" title="Monitor"><Icon name="pulse" /><span className="nl">Monitor</span><MonitorBadge /></NavLink>}
          {hasRole(user, "admin") && <NavLink to="/admin" data-tour="nav-admin" title="Admin"><Icon name="admin" /><span className="nl">Admin</span></NavLink>}
        </nav>
        {resume && <Link to={`/rec/${resume.id}`} className="sb-resume" title="Your marks and settings are kept. Click to go back to this recording.">✎ Continue editing<span>{resume.filename}</span></Link>}
        <div className="sb-foot">
          <div className="sb-user">
            <span className="avatar" aria-hidden="true">{initials(user.display_name || user.username)}</span>
            <span className="uname">{user.display_name}<span className="urole">{user.roles.join(", ")}</span></span>
          </div>
          <div className="sb-tools">
            <HelpButton />
            <ThemeToggle />
            {hasRole(user, "admin", "editor") && <NavLink to="/mpv" className="signout" aria-label="My mpv token" title="My mpv token (send In/Out from the mpv player)"><Icon name="scissors" /></NavLink>}
            <button className="signout" onClick={logout} aria-label="Sign out" title="Sign out"><Icon name="logout" /></button>
          </div>
          <div className="sb-ver mono">v{__APP_VERSION__}</div>
        </div>
      </aside>
      <div className="content">
        <LicenseBanner isAdmin={hasRole(user, "admin")} />
        <main id="main" tabIndex={-1}>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/recordings" element={<Library />} />
            <Route path="/rec/:id" element={<EditorRoute />} />
            <Route path="/live" element={<Live />} />
            {hasRole(user, "admin", "editor") && <Route path="/mpv" element={<MpvTokenPage />} />}
            <Route path="/pending" element={<Navigate to="/live" replace />} />
            <Route path="/exports" element={<Exports />} />
            <Route path="/exports/:id" element={<ExportDetail />} />
            {hasRole(user, "admin", "approver") && <Route path="/review" element={<Review />} />}
            <Route path="/calendar" element={<Calendar />} />
            <Route path="/performance" element={<Performance />} />
            {hasRole(user, "admin", "approver") && <Route path="/monitor" element={<Monitor />} />}
            {hasRole(user, "admin") && <Route path="/admin" element={<Admin />} />}
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
        </main>
        <HelpBot />
        <Resizers />
      </div>
    </div>
  );
}
