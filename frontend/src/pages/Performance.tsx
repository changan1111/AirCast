import { useEffect, useState } from "react";
import { PageSkel } from "../components/States";
import { api, fmtDate, fmtNum, hasRole, PLATFORM_NAME } from "../api";
import { useAuth } from "../auth";
import PageHead from "../components/PageHead";

const hourLabel = (h: number) => (h === 0 ? "12 AM" : h < 12 ? `${h} AM` : h === 12 ? "12 PM" : `${h - 12} PM`);
const mins = (m: number | null) => (m == null ? "–" : m < 90 ? `${m} min` : `${(m / 60).toFixed(1)} h`);

export default function Performance() {
  const { user } = useAuth();
  const privileged = hasRole(user, "admin", "approver");
  const [days, setDays] = useState(30);
  const [platform, setPlatform] = useState("");
  const [mine, setMine] = useState(false);
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState("");
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

  useEffect(() => {
    const load = () => api("GET", `/api/analytics/summary?days=${days}&tz=${encodeURIComponent(tz)}&mine=${mine}${platform ? `&platform=${platform}` : ""}`).then((x) => { setD(x); setErr(""); }).catch((e) => setErr(e.message));
    load(); const iv = setInterval(load, 60000); return () => clearInterval(iv);
  }, [days, platform, mine, tz]);

  const t = d?.totals;
  const maxDay = Math.max(1, ...(d?.by_day || []).map((x: any) => x.views || x.published));
  const maxHour = Math.max(1, ...(d?.by_hour || []).map((x: any) => x.avg_views));
  const topHours = [...(d?.by_hour || [])].sort((a: any, b: any) => b.avg_views - a.avg_views).slice(0, 3).map((x: any) => x.hour);
  const maxPlat = Math.max(1, ...(d?.by_platform || []).map((x: any) => x.views));

  return (
    <div>
      <PageHead title="Performance" sub={d?.scope === "mine" ? "How the clips you made are doing." : "Which clips work, and how the team is doing."}>
        <select value={days} onChange={(e) => setDays(+e.target.value)} style={{ width: "auto" }}>
          <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option><option value={365}>Last year</option>
        </select>
        <select value={platform} onChange={(e) => setPlatform(e.target.value)} style={{ width: "auto" }}>
          <option value="">All platforms</option>
          {Object.entries(PLATFORM_NAME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {privileged && <label className="checklist" style={{ margin: 0 }}><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only my clips</label>}
      </PageHead>
      {err && <div className="error" role="alert">{err}</div>}
      {!d && !err && <PageSkel />}
      {d && (
        <>
          <div className="kpis">
            <div className="kpi"><div className="v">{t.published}</div><div className="l">Posts published</div></div>
            <div className="kpi"><div className="v">{fmtNum(t.views)}</div><div className="l">Views</div></div>
            <div className="kpi"><div className="v">{fmtNum(t.engagement)}</div><div className="l">Likes, comments, shares</div></div>
            <div className="kpi"><div className="v">{t.engagement_rate == null ? "–" : `${t.engagement_rate}%`}</div><div className="l">Engagement rate</div></div>
            <div className="kpi"><div className="v">{fmtNum(t.avg_views)}</div><div className="l">Average views per post</div></div>
          </div>
          {(d.awaiting_numbers > 0 || d.number_problems > 0) && (
            <div className="warnbox small">
              {d.awaiting_numbers} post(s) have no numbers yet{d.number_problems > 0 ? `, ${d.number_problems} of them because the platform did not give them (permission missing, post removed, or account disconnected)` : " (the first reading comes about an hour after posting)"}.
              {privileged && d.number_problems > 0 && " See the Monitor page."}
            </div>
          )}

          <div className="two">
            <div className="panel">
              <h3>Views by day posted</h3>
              {!d.by_day.length ? <div className="muted">No posts in this period.</div> : (
                <>
                  <div className="bars">
                    {d.by_day.map((x: any) => <div key={x.day} className="bar" style={{ height: `${Math.max(3, ((x.views || x.published) / maxDay) * 100)}%` }} title={`${x.day}: ${x.published} post(s), ${fmtNum(x.views)} views`} />)}
                  </div>
                  <div className="muted small" style={{ display: "flex", justifyContent: "space-between" }}><span>{d.by_day[0].day}</span><span>{d.by_day[d.by_day.length - 1].day}</span></div>
                </>
              )}
            </div>
            <div className="panel">
              <h3>By platform</h3>
              {!d.by_platform.length && <div className="muted">No posts in this period.</div>}
              {d.by_platform.map((x: any) => (
                <div key={x.platform} className="hbar"><span className="t">{PLATFORM_NAME[x.platform]}</span><span className="track"><span className="fill" style={{ display: "block", width: `${(x.views / maxPlat) * 100}%` }} /></span><span className="n">{fmtNum(x.views)}</span></div>
              ))}
              {d.by_platform.length > 0 && <div className="muted small" style={{ marginTop: 6 }}>Posts: {d.by_platform.map((x: any) => `${PLATFORM_NAME[x.platform]} ${x.published}`).join(" · ")}</div>}
            </div>
          </div>

          <div className="panel">
            <h3>Top clips</h3>
            {!d.top.length ? <div className="muted">No numbers yet.</div> : (
              <table className="grid"><thead><tr><th scope="col">Clip</th><th scope="col">Where</th><th scope="col">Made by</th><th scope="col">Posted</th><th scope="col">Views</th><th scope="col">Likes</th><th scope="col">Comments</th><th scope="col">Shares</th><th scope="col">Engagement</th></tr></thead><tbody>
                {d.top.map((r: any) => (
                  <tr key={r.publication_id}>
                    <td>{r.external_url ? <a href={r.external_url} target="_blank" rel="noreferrer">{r.title}</a> : r.title}</td>
                    <td>{PLATFORM_NAME[r.platform]}</td><td>{r.editor || "–"}</td><td className="nw">{fmtDate(r.finished_at)}</td>
                    <td><b>{fmtNum(r.views)}</b></td><td>{fmtNum(r.likes)}</td><td>{fmtNum(r.comments)}</td><td>{fmtNum(r.shares)}</td><td>{r.engagement_rate == null ? "–" : `${r.engagement_rate}%`}</td>
                  </tr>
                ))}
              </tbody></table>
            )}
          </div>

          <div className="two" style={{ marginTop: 16 }}>
            <div className="panel">
              <h3>Best time to post</h3>
              {!d.by_hour.length ? <div className="muted">Not enough numbers yet.</div> : d.by_hour.map((x: any) => (
                <div key={x.hour} className="hbar"><span className="t">{hourLabel(x.hour)}</span><span className="track"><span className={`fill${topHours.includes(x.hour) ? " ok" : ""}`} style={{ display: "block", width: `${(x.avg_views / maxHour) * 100}%` }} /></span><span className="n">{fmtNum(x.avg_views)} · {x.published}×</span></div>
              ))}
              <div className="muted small" style={{ marginTop: 6 }}>Average views by the hour a clip was posted (your time zone, {tz}). Green = best three hours. {t.published < 20 ? "Only a few posts so far: treat this as a hint, not a rule." : ""}</div>
            </div>
            {privileged && d.scope === "all" && (
              <div className="panel">
                <h3>Editors</h3>
                {!d.editors.length ? <div className="muted">No clips in this period.</div> : (
                  <table className="grid"><thead><tr><th scope="col">Editor</th><th scope="col">Clips made</th><th scope="col">Approved</th><th scope="col">Published</th><th scope="col">Views</th><th scope="col">Avg/post</th></tr></thead><tbody>
                    {d.editors.map((e: any) => <tr key={e.user_id}><td>{e.name}</td><td>{e.clips_made}</td><td>{e.approved}</td><td>{e.published}</td><td><b>{fmtNum(e.views)}</b></td><td>{fmtNum(e.avg_views)}</td></tr>)}
                  </tbody></table>
                )}
                {d.approvers.length > 0 && (
                  <>
                    <h3 style={{ marginTop: 14 }}>Reviewers</h3>
                    <table className="grid"><thead><tr><th scope="col">Reviewer</th><th scope="col">Reviewed</th><th scope="col">Approved</th><th scope="col">Rejected</th><th scope="col">Average time to review</th></tr></thead><tbody>
                      {d.approvers.map((a: any) => <tr key={a.user_id}><td>{a.name}</td><td>{a.reviewed}</td><td>{a.approved}</td><td>{a.rejected}</td><td>{mins(a.avg_minutes)}</td></tr>)}
                    </tbody></table>
                  </>
                )}
              </div>
            )}
          </div>
          <div className="muted small">
            “Views” are counted by each platform in its own way (YouTube views, Instagram and Facebook reel plays, X impressions), so compare clips on the same platform. Numbers are read about 1 hour, 6 hours, 1 day, 3 days, 1 week, 2 weeks and 30 days after posting.
            {d.last_checked ? ` Last reading: ${fmtDate(d.last_checked)}.` : ""}
          </div>
        </>
      )}
    </div>
  );
}
