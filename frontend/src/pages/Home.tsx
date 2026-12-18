import { ReactNode, useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, hasRole, PLATFORM_NAME } from "../api";
import { useAuth } from "../auth";
import PageHead from "../components/PageHead";
import Icon from "../components/Icons";
import { Skel } from "../components/States";

interface Dash {
  recordings: { today: number; ready: number; recording_now: number; latest: { id: number; filename: string; recorded_at: string; state: string }[] };
  review: { waiting: number; rejected: number; scope: "all" | "mine"; items: { id: number; title: string; submitted_at: string | null; by: string | null }[] };
  scheduled: { today: number; posted_today: number; items: { id: number; export_id: number; platform: string; scheduled_at: string; account_label: string; title: string }[] };
  failures: {
    total: number; exports: number; posts: number;
    export_items: { id: number; title: string; error: string | null; at: string }[];
    post_items: { id: number; export_id: number; platform: string; state: string; last_error: string | null; at: string; title: string }[];
  };
}

const hhmm = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const hello = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"; };
/** The person's own "today", sent to the server so "today" means today where they sit. */
const todayRange = () => { const a = new Date(); a.setHours(0, 0, 0, 0); const b = new Date(a); b.setDate(b.getDate() + 1); return { day_start: a.toISOString(), day_end: b.toISOString() }; };

/** One tile. The big number is a link to the page where the work is done; the short list under it links to single items. */
function Tile({ to, tone, icon, count, label, sub, children, tour }: { to: string; tone: "" | "warn" | "bad"; icon: string; count: number | string; label: string; sub?: ReactNode; children?: ReactNode; tour?: string }) {
  return (
    <section className={`hometile${tone ? ` ${tone}` : ""}`} data-tour={tour}>
      <Link to={to} className="tile-main" aria-label={`${count} ${label}. Open`}>
        <span className="tile-ico" aria-hidden="true"><Icon name={icon} /></span>
        <span className="tile-num">{count}</span>
        <span className="tile-label">{label}</span>
        {sub && <span className="tile-sub">{sub}</span>}
      </Link>
      {children && <ul className="tile-list">{children}</ul>}
    </section>
  );
}

export default function Home() {
  const { user } = useAuth();
  const [d, setD] = useState<Dash | null>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => {
    const r = todayRange();
    api<Dash>("GET", `/api/dashboard?day_start=${encodeURIComponent(r.day_start)}&day_end=${encodeURIComponent(r.day_end)}`).then((x) => { setD(x); setErr(""); }).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => { load(); const iv = setInterval(load, 30000); return () => clearInterval(iv); }, [load]);

  const approver = hasRole(user, "admin", "approver");
  const first = (user?.display_name || user?.username || "").split(/\s+/)[0];
  const date = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });

  const failTo = d && d.failures.posts > 0 && approver ? "/monitor" : d && d.failures.exports > 0 ? "/exports?status=failed" : approver ? "/monitor" : "/exports?status=failed";
  return (
    <div>
      <PageHead title={`${hello()}${first ? `, ${first}` : ""}`} sub={`${date}. What needs you today. Each box opens the page where you can act on it.`} />
      {err && <div className="error" role="alert">{err}</div>}
      {!d && !err && <div className="homegrid" role="status" aria-label="Loading">{Array.from({ length: 4 }, (_, i) => <div key={i} className="hometile"><Skel w={90} h={16} /><Skel w={60} h={38} style={{ marginTop: 12 }} /><Skel w="70%" style={{ marginTop: 12 }} /></div>)}</div>}
      {d && (
        <div className="homegrid">
          <Tile to="/recordings?range=today" tone="" icon="library" count={d.recordings.today} label={d.recordings.today === 1 ? "recording today" : "recordings today"}
            sub={d.recordings.recording_now ? `${d.recordings.ready} ready · ${d.recordings.recording_now} still recording` : d.recordings.today ? `${d.recordings.ready} ready to clip` : "Nothing recorded yet today"} tour="tile-recordings">
            {d.recordings.latest.map((r) => (
              <li key={r.id}>{r.state === "COMPLETE" ? <Link to={`/rec/${r.id}`}><span className="tl-time">{hhmm(r.recorded_at)}</span> {r.filename}</Link> : <span><span className="tl-time">{hhmm(r.recorded_at)}</span> {r.filename} <span className="muted">· recording…</span></span>}</li>
            ))}
          </Tile>

          <Tile to={approver ? "/review" : "/exports?status=in_review"} tone={d.review.waiting ? "warn" : ""} icon="review" count={d.review.waiting}
            label={d.review.scope === "all" ? "clips waiting for review" : "of your clips waiting for review"}
            sub={d.review.waiting ? (d.review.scope === "all" ? "Open the review queue" : "Waiting for the approver") : "Nothing is waiting"} tour="tile-review">
            {d.review.items.map((x) => <li key={x.id}><Link to={`/exports/${x.id}`}>{x.title}</Link>{x.by && d.review.scope === "all" && <span className="muted"> · {x.by}</span>}</li>)}
            {d.review.rejected > 0 && <li><Link to="/exports?status=rejected" className="badtext">{d.review.rejected} sent back to you: see why</Link></li>}
          </Tile>

          <Tile to="/calendar" tone="" icon="calendar" count={d.scheduled.today} label={d.scheduled.today === 1 ? "post scheduled for today" : "posts scheduled for today"}
            sub={d.scheduled.posted_today ? `${d.scheduled.posted_today} already posted today` : d.scheduled.today ? "Still to go out" : "Nothing scheduled"} tour="tile-scheduled">
            {d.scheduled.items.map((x) => <li key={x.id}><Link to={`/exports/${x.export_id}`}><span className="tl-time">{hhmm(x.scheduled_at)}</span> {PLATFORM_NAME[x.platform] || x.platform} · {x.title}</Link></li>)}
          </Tile>

          <Tile to={failTo} tone={d.failures.total ? "bad" : ""} icon="pulse" count={d.failures.total} label={d.failures.total === 1 ? "failure needing attention" : "failures needing attention"}
            sub={d.failures.total ? [d.failures.exports ? `${d.failures.exports} export${d.failures.exports > 1 ? "s" : ""}` : "", d.failures.posts ? `${d.failures.posts} post${d.failures.posts > 1 ? "s" : ""}` : ""].filter(Boolean).join(" · ") : "All clear"} tour="tile-failures">
            {d.failures.export_items.map((x) => <li key={`e${x.id}`}><Link to={`/exports/${x.id}`}>Export failed · {x.title}</Link>{x.error && <div className="muted small" title={x.error}>{x.error.slice(0, 90)}</div>}</li>)}
            {d.failures.post_items.map((x) => <li key={`p${x.id}`}><Link to={`/exports/${x.export_id}`}>{x.state === "needs_attention" ? "Needs a person" : "Post failed"} · {PLATFORM_NAME[x.platform] || x.platform} · {x.title}</Link>{x.last_error && <div className="muted small" title={x.last_error}>{x.last_error.slice(0, 90)}</div>}</li>)}
          </Tile>
        </div>
      )}
    </div>
  );
}
