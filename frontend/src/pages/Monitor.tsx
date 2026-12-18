import { useCallback, useEffect, useState } from "react";
import { PageSkel } from "../components/States";
import { Link } from "react-router-dom";
import { api, fmtDate, PLATFORM_NAME } from "../api";
import PageHead from "../components/PageHead";

const nice = (s: string) => s.replace(/_/g, " ");
const HEALTH: Record<string, string> = { ok: "ok", warn: "warn", bad: "bad", off: "muted" };
const HEALTH_TEXT: Record<string, string> = { ok: "Connected", warn: "Expiring soon", bad: "Reconnect needed", off: "Switched off" };

export default function Monitor() {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => { api("GET", "/api/publishing/monitor").then((x) => { setD(x); setErr(""); }).catch((e) => setErr(e.message)); }, []);
  useEffect(() => { load(); const iv = setInterval(load, 20000); return () => clearInterval(iv); }, [load]);

  if (err) return <div className="error" role="alert">{err}</div>;
  if (!d) return <PageSkel />;
  const c = d.counts;
  const maxErr = Math.max(1, ...d.error_classes.map((x: any) => x.n));
  return (
    <div>
      <PageHead title="Publishing monitor" sub="Is publishing healthy right now? This page refreshes by itself every 20 seconds.">
        <button onClick={load}>Refresh</button>
      </PageHead>

      {!d.alerts.length && <div className="okbox">Everything looks healthy: the worker is running, accounts are connected and nothing needs attention.</div>}
      {d.alerts.map((a: any, i: number) => <div key={i} className={`alert ${a.level}`}><span>{a.level === "bad" ? "⛔" : a.level === "warn" ? "⚠" : "ℹ"}</span><span>{a.message}</span></div>)}

      <div className="kpis" style={{ marginTop: 14 }}>
        <div className={`kpi ${d.worker.alive ? "ok" : "bad"}`}><div className="v">{d.worker.alive ? "Running" : "STOPPED"}</div><div className="l">Background worker</div></div>
        <div className={`kpi ${d.publishing_enabled ? "ok" : "warn"}`}><div className="v">{d.publishing_enabled ? "ON" : "OFF"}</div><div className="l">Publishing switch</div></div>
        <div className="kpi"><div className="v">{c.scheduled}</div><div className="l">Scheduled</div></div>
        <div className="kpi"><div className="v">{c.queued + c.running}</div><div className="l">Posting now / queued</div></div>
        <div className={`kpi ${c.waiting ? "warn" : ""}`}><div className="v">{c.waiting}</div><div className="l">Paused</div></div>
        <div className={`kpi ${c.needs_attention ? "bad" : ""}`}><div className="v">{c.needs_attention}</div><div className="l">Need a person</div></div>
        <div className={`kpi ${c.failed_24h ? "warn" : ""}`}><div className="v">{c.failed_24h}</div><div className="l">Failed (24 h)</div></div>
        <div className="kpi ok"><div className="v">{c.published_24h}</div><div className="l">Published (24 h)</div></div>
      </div>
      <div className="muted small" style={{ marginBottom: 14 }}>
        Platforms: {d.platforms.map((p: any) => `${PLATFORM_NAME[p.platform]} ${p.mode === "dry_run" ? "(dry run)" : p.mode}`).join(" · ")}. Last update {fmtDate(d.generated_at)}.
      </div>

      {d.attention.length > 0 && (
        <div className="panel">
          <h3>Needs a look</h3>
          <table className="grid"><thead><tr><th scope="col">When</th><th scope="col">Clip</th><th scope="col">Where</th><th scope="col">Status</th><th scope="col">Why</th></tr></thead><tbody>
            {d.attention.map((r: any) => (
              <tr key={r.id}>
                <td className="nw">{fmtDate(r.when_at)}</td>
                <td><Link to={`/exports/${r.export_id}`}>{r.title}</Link></td>
                <td>{PLATFORM_NAME[r.platform]}<div className="muted small">{r.account_label}</div></td>
                <td><span className={`badge ${r.state === "failed" || r.state === "needs_attention" ? "bad" : "warn"}`}>{r.state === "queued" ? "late" : nice(r.state)}</span></td>
                <td className="small">{r.last_error || (r.state === "queued" ? "Its scheduled time has passed but it has not started." : "")}</td>
              </tr>
            ))}
          </tbody></table>
        </div>
      )}

      <div className="two" style={{ marginTop: 16 }}>
        <div className="panel">
          <h3>Next scheduled posts</h3>
          {!d.next_scheduled.length && <div className="muted">Nothing is scheduled.</div>}
          {d.next_scheduled.map((n: any) => <div key={n.id} style={{ margin: "7px 0" }}><b>{fmtDate(n.when_at)}</b> · {PLATFORM_NAME[n.platform]} <span className="muted small">{n.account_label}</span><div>{n.title}</div></div>)}
          <div className="small" style={{ marginTop: 8 }}><Link to="/calendar">Open the calendar →</Link></div>
        </div>
        <div className="panel">
          <h3>Platform limits (last 24 hours)</h3>
          {!d.quota.length && <div className="muted">No limits to show.</div>}
          {d.quota.map((q: any) => (
            <div key={q.platform} className="hbar"><span className="t">{PLATFORM_NAME[q.platform]}</span><span className="track"><span className={`fill ${q.pct >= 100 ? "bad" : q.pct >= 80 ? "warn" : "ok"}`} style={{ display: "block", width: `${Math.min(100, q.pct)}%` }} /></span><span className="n">{q.used}/{q.limit}</span></div>
          ))}
          <div className="muted small" style={{ marginTop: 6 }}>Counts posts AirCast sent. The platforms' own limits may differ; see the publishing guide.</div>
        </div>
      </div>

      <div className="panel">
        <h3>Accounts</h3>
        {!d.accounts.length ? <div className="muted">No account is connected yet (Admin → Publishing).</div> : (
          <table className="grid"><thead><tr><th scope="col">Account</th><th scope="col">Status</th><th scope="col">Posts (30 days)</th><th scope="col">Failed</th><th scope="col">Last worked</th><th scope="col">Access valid until</th></tr></thead><tbody>
            {d.accounts.map((a: any) => (
              <tr key={a.id}>
                <td>{PLATFORM_NAME[a.platform]}<div className="muted small">{a.label}{a.external_name ? ` (${a.external_name})` : ""}</div></td>
                <td><span className={`badge ${HEALTH[a.health]}`}>{HEALTH_TEXT[a.health]}</span>{a.status_detail && a.health !== "ok" && <div className="muted small">{a.status_detail}</div>}</td>
                <td>{a.published_30d}</td><td>{a.failed_30d ? <b className="err">{a.failed_30d}</b> : 0}</td>
                <td className="nw">{fmtDate(a.last_ok_at)}</td><td className="nw">{a.token_expires_at ? fmtDate(a.token_expires_at) : "renews itself"}</td>
              </tr>
            ))}
          </tbody></table>
        )}
      </div>

      <div className="two" style={{ marginTop: 16 }}>
        <div className="panel">
          <h3>Success rate (7 days)</h3>
          {!d.success_7d.length && <div className="muted">No posts in the last 7 days.</div>}
          {d.success_7d.map((s: any) => (
            <div key={s.platform} className="hbar"><span className="t">{PLATFORM_NAME[s.platform]}</span><span className="track"><span className={`fill ${s.rate == null ? "" : s.rate >= 95 ? "ok" : s.rate >= 80 ? "warn" : "bad"}`} style={{ display: "block", width: `${s.rate ?? 0}%` }} /></span><span className="n">{s.rate == null ? "–" : `${s.rate}%`} ({s.published}/{s.published + s.failed})</span></div>
          ))}
        </div>
        <div className="panel">
          <h3>Why posts failed (7 days)</h3>
          {!d.error_classes.length && <div className="muted">No failures.</div>}
          {d.error_classes.map((e: any) => <div key={e.error_class} className="hbar"><span className="t">{nice(e.error_class)}</span><span className="track"><span className="fill bad" style={{ display: "block", width: `${(e.n / maxErr) * 100}%` }} /></span><span className="n">{e.n}</span></div>)}
        </div>
      </div>
      <div className="muted small">
        Numbers (views, likes): {d.metrics.pending} post(s) waiting for their next reading{d.metrics.problems ? `, ${d.metrics.problems} cannot be read` : ""}{d.metrics.last_checked ? `; last reading ${fmtDate(d.metrics.last_checked)}` : ""}.
      </div>
    </div>
  );
}
