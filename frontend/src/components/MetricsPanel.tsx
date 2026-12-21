import { useCallback, useEffect, useState } from "react";
import { api, fmtBytes } from "../api";
import { EmptyState, SkelRows } from "./States";

interface Row {
  id: number; recording_id: number; filename: string; rel_path: string;
  original_size_bytes: number | null; duration_s: number | null; codec: string | null; width: number | null; height: number | null;
  index_started_at: string; check_started_at: string | null; index_ended_at: string | null;
  index_took_s: number | null; settle_s: number | null; check_took_s: number | null; check_attempts: number;
  index_status: "waiting" | "indexed" | "rejected"; index_reason: string | null; index_backfilled: boolean;
  proxy_queued_at: string | null; proxy_started_at: string | null; proxy_ended_at: string | null;
  proxy_took_s: number | null; proxy_wait_s: number | null; proxy_outcome: string | null; proxy_frames: number | null;
  proxy_method: string | null; proxy_size_bytes: number | null; proxy_error: string | null; proxy_attempt: number | null;
  size_pct: number | null; speed_x: number | null; ready_after_s: number | null;
  window_count: number; window_bytes: number; window_took_s: number;
}
interface List { total: number; page: number; per: number; items: Row[] }
interface Summary {
  days: number; timezone: string;
  index: { n: number; indexed: number; rejected: number; original_bytes: number; avg_index_s: number | null; p95_index_s: number | null; avg_settle_s: number | null; avg_check_s: number | null };
  proxy: { built: number; failed: number; retried: number; running: number; proxy_bytes: number; avg_took_s: number | null; p95_took_s: number | null; avg_wait_s: number | null; p95_wait_s: number | null };
  size_ratio: number | null; speed_x: number | null;
  per_day: { day: string; recordings: number; original_bytes: number; avg_index_s: number | null; previews: number; proxy_bytes: number; avg_wait_s: number | null; avg_took_s: number | null; failed: number }[];
  by_method: { method: string; n: number; avg_took_s: number | null; speed_x: number | null }[];
}

type View = "all" | "problems" | "no_preview" | "running";
const VIEWS: [View, string][] = [["all", "All"], ["problems", "Problems"], ["no_preview", "No preview yet"], ["running", "In progress"]];
const PERIODS: [number, string][] = [[1, "Last 24 hours"], [7, "Last 7 days"], [30, "Last 30 days"]];
const PER = 50;
const SLOW_WAIT_S = 300;           // a preview that waited more than 5 minutes in the queue is shown in amber

const pad = (n: number) => String(n).padStart(2, "0");
/** "10:15:03" for today, "20 Dec 10:15:03" for another day (seconds matter here, the timings are short). */
function stamp(iso: string | null | undefined) {
  if (!iso) return "–";
  const d = new Date(iso);
  if (isNaN(+d)) return "–";
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  return d.toDateString() === new Date().toDateString() ? t : `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${t}`;
}
const full = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : "");
/** 42 -> "42s", 250 -> "4m 10s", 5400 -> "1h 30m". */
function secs(n: number | null | undefined) {
  if (n == null) return "–";
  if (n < 1) return "<1s";
  if (n < 60) return `${Math.round(n)}s`;
  if (n < 3600) return `${Math.floor(n / 60)}m ${pad(Math.round(n % 60))}s`;
  return `${Math.floor(n / 3600)}h ${pad(Math.floor((n % 3600) / 60))}m`;
}
const bytes = (n: number | null | undefined) => (n == null ? "–" : fmtBytes(Number(n)));
const dayLabel = (iso: string) => new Date(iso + "T12:00:00").toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

function indexBadge(r: Row) {
  if (r.index_status === "indexed") return <span className="badge ok">Indexed</span>;
  if (r.index_status === "rejected") return <span className="badge bad" title={r.index_reason || undefined}>Rejected</span>;
  return <span className="badge warn" title="Waiting for the file to stop changing, then the checks run">Checking</span>;
}
function proxyBadge(r: Row) {
  switch (r.proxy_outcome) {
    case "succeeded": return <span className="badge ok">Preview ready</span>;
    case "running": return <span className="badge warn">Building</span>;
    case "retry": return <span className="badge warn" title={r.proxy_error || undefined}>Will retry</span>;
    case "failed": return <span className="badge bad" title={r.proxy_error || undefined}>Failed</span>;
    case "interrupted": return <span className="badge bad" title="The worker stopped while this preview was being made">Interrupted</span>;
    case "cancelled": return <span className="badge muted">Cancelled</span>;
    default: return r.index_status === "indexed" ? <span className="badge muted" title="Not built yet: it is made when somebody opens the recording">On demand</span> : null;
  }
}

/** Metrics tab: for every recording, when indexing started and ended, when its preview (proxy) started and ended, and the original and preview sizes. */
export default function MetricsPanel() {
  const [text, setText] = useState(""), [q, setQ] = useState("");
  const [days, setDays] = useState(7), [view, setView] = useState<View>("all"), [page, setPage] = useState(0);
  const [list, setList] = useState<List | null>(null), [sum, setSum] = useState<Summary | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => { const t = window.setTimeout(() => { setQ(text.trim()); setPage(0); }, 300); return () => window.clearTimeout(t); }, [text]);

  const load = useCallback(async () => {
    try {
      const p = new URLSearchParams({ q, days: String(days), view, page: String(page), per: String(PER) });
      const [l, s] = await Promise.all([api<List>("GET", `/api/metrics?${p}`), api<Summary>("GET", `/api/metrics/summary?days=${days}`)]);
      setList(l); setSum(s); setErr("");
    } catch (e: any) { setErr(e.message || "could not read the metrics"); }
  }, [q, days, view, page]);

  useEffect(() => {
    let alive = true, t: number | undefined;
    const tick = async () => { if (!document.hidden) await load(); if (alive) t = window.setTimeout(tick, 15000); };
    tick();
    return () => { alive = false; if (t) window.clearTimeout(t); };
  }, [load]);

  const csv = `/api/metrics/export.csv?${new URLSearchParams({ q, days: String(days), view })}`;
  const total = list?.total ?? 0;
  const chip = (on: boolean, label: string, click: () => void) => <button key={label} className={`fchip${on ? " on" : ""}`} aria-pressed={on} onClick={click}>{label}</button>;

  return (
    <div>
      {err && <div className="error" role="alert">{err}</div>}

      <div className="filters lib">
        <input type="search" placeholder="Search by file name…" aria-label="Search metrics by file name" value={text} onChange={(e) => setText(e.target.value)} />
        <div className="fchips" role="group" aria-label="Period">{PERIODS.map(([d, label]) => chip(days === d, label, () => { setDays(d); setPage(0); }))}</div>
      </div>
      <div className="libmeta">
        <div className="fchips" role="group" aria-label="Show">{VIEWS.map(([v, label]) => chip(view === v, label, () => { setView(v); setPage(0); }))}</div>
        <span className="muted small" aria-live="polite">{list ? `${total} recording${total === 1 ? "" : "s"}` : ""}</span>
        <span style={{ flex: 1 }} />
        <button onClick={() => { window.location.href = csv; }} title="All rows for this search and period, to open in Excel">Download CSV</button>
      </div>

      {sum && (
        <>
          <div className="kpis">
            <div className="kpi"><div className="v">{sum.index.indexed}</div><div className="l">Indexed · {bytes(sum.index.original_bytes)}</div></div>
            <div className="kpi"><div className="v">{secs(sum.index.avg_index_s)}</div><div className="l">Index time avg · slowest 1 in 20: {secs(sum.index.p95_index_s)}</div></div>
            <div className="kpi"><div className="v">{sum.proxy.built}</div><div className="l">Previews built · {bytes(sum.proxy.proxy_bytes)}{sum.size_ratio != null ? ` (${(sum.size_ratio * 100).toFixed(1)}% of original)` : ""}</div></div>
            <div className={`kpi${(sum.proxy.avg_wait_s || 0) > SLOW_WAIT_S ? " warn" : ""}`}><div className="v">{secs(sum.proxy.avg_wait_s)}</div><div className="l">Queue wait avg · slowest 1 in 20: {secs(sum.proxy.p95_wait_s)}</div></div>
            <div className="kpi"><div className="v">{secs(sum.proxy.avg_took_s)}</div><div className="l">Preview build avg · slowest 1 in 20: {secs(sum.proxy.p95_took_s)}{sum.speed_x ? ` · ${sum.speed_x.toFixed(1)}× real time` : ""}</div></div>
            <div className={`kpi${sum.proxy.failed || sum.index.rejected ? " bad" : ""}`}><div className="v">{sum.proxy.failed + sum.index.rejected}</div><div className="l">Problems · {sum.index.rejected} rejected, {sum.proxy.failed} preview failed</div></div>
          </div>
          <details style={{ marginBottom: 14 }}>
            <summary className="small" style={{ cursor: "pointer" }}>Day by day and by build method</summary>
            <div className="tablewrap" style={{ marginTop: 8 }}>
              <table className="grid">
                <thead><tr><th scope="col">Day</th><th scope="col">Recordings</th><th scope="col">Original</th><th scope="col">Index avg</th><th scope="col">Previews</th><th scope="col">Preview size</th><th scope="col">Queue wait avg</th><th scope="col">Build avg</th><th scope="col">Failed</th></tr></thead>
                <tbody>
                  {sum.per_day.map((d) => (
                    <tr key={d.day}><td className="nw">{dayLabel(d.day)}</td><td>{d.recordings}</td><td className="nw">{bytes(d.original_bytes)}</td><td className="nw">{secs(d.avg_index_s)}</td><td>{d.previews}</td><td className="nw">{bytes(d.proxy_bytes)}</td><td className="nw">{secs(d.avg_wait_s)}</td><td className="nw">{secs(d.avg_took_s)}</td><td>{d.failed ? <b className="err">{d.failed}</b> : 0}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
            {sum.by_method.length > 0 && (
              <div className="tablewrap" style={{ marginTop: 10 }}>
                <table className="grid">
                  <thead><tr><th scope="col">Build method</th><th scope="col">Previews</th><th scope="col">Build avg</th><th scope="col">Speed (× real time)</th></tr></thead>
                  <tbody>{sum.by_method.map((m) => <tr key={m.method}><td>{m.method}</td><td>{m.n}</td><td className="nw">{secs(m.avg_took_s)}</td><td>{m.speed_x ? `${m.speed_x.toFixed(1)}×` : "–"}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </details>
        </>
      )}

      <div className="tablewrap">
        <table className="grid">
          <thead>
            <tr>
              <th scope="col">Recording</th><th scope="col">Original size</th>
              <th scope="col">Index start</th><th scope="col">Index end</th><th scope="col">Index took</th>
              <th scope="col">Proxy start</th><th scope="col">Proxy end</th><th scope="col">Proxy took</th><th scope="col">Proxy size</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {!list && !err && <SkelRows rows={8} cols={10} />}
            {list?.items.map((r) => {
              const approx = r.index_backfilled ? "≈ " : "";
              const slow = (r.proxy_wait_s || 0) > SLOW_WAIT_S;
              return (
                <tr key={r.id}>
                  <td title={r.rel_path}>
                    {r.filename}
                    <div className="muted small">{[r.duration_s ? secs(r.duration_s) : null, r.width && r.height ? `${r.width}×${r.height}` : null, r.codec].filter(Boolean).join(" · ")}</div>
                  </td>
                  <td className="nw">{bytes(r.original_size_bytes)}</td>
                  <td className="mono nw" title={full(r.index_started_at)}>{approx}{stamp(r.index_started_at)}<div className="muted small">first seen</div></td>
                  <td className="mono nw" title={full(r.index_ended_at)}>{stamp(r.index_ended_at)}</td>
                  <td className="nw">
                    {secs(r.index_took_s)}
                    {r.index_took_s != null && <div className="muted small" title="Waiting for the file to stop changing, then the checks (ffprobe and decoding the end of the file)">settle {secs(r.settle_s)} · checks {secs(r.check_took_s)}</div>}
                  </td>
                  <td className="mono nw" title={full(r.proxy_started_at)}>
                    {stamp(r.proxy_started_at)}
                    {r.proxy_wait_s != null && <div className={`small ${slow ? "err" : "muted"}`} title="Time in the queue before the build started">waited {secs(r.proxy_wait_s)}</div>}
                  </td>
                  <td className="mono nw" title={full(r.proxy_ended_at)}>{stamp(r.proxy_ended_at)}</td>
                  <td className="nw">
                    {secs(r.proxy_took_s)}
                    {r.speed_x != null && <div className="muted small">{r.speed_x}× real time{r.proxy_method ? ` · ${r.proxy_method}` : ""}</div>}
                  </td>
                  <td className="nw">
                    {bytes(r.proxy_size_bytes)}
                    {r.size_pct != null && <div className="muted small">{r.size_pct}% of original</div>}
                    {r.window_count > 0 && <div className="muted small" title="One-minute preview windows made for this recording">+ {r.window_count} window{r.window_count === 1 ? "" : "s"} · {bytes(r.window_bytes)}</div>}
                  </td>
                  <td>
                    {indexBadge(r)} {proxyBadge(r)}
                    {r.index_reason && r.index_status === "rejected" && <div className="muted small">{r.index_reason}</div>}
                    {r.proxy_error && (r.proxy_outcome === "failed" || r.proxy_outcome === "retry") && <div className="muted small">{r.proxy_error}</div>}
                    {r.ready_after_s != null && <div className="muted small" title="From the moment the file was first seen to the preview being ready">ready after {secs(r.ready_after_s)}</div>}
                  </td>
                </tr>
              );
            })}
            {list && !list.items.length && (
              <tr><td colSpan={10}><EmptyState icon="pulse" title={q ? "No recording matches that name" : "Nothing recorded for this period yet"} hint={q ? "Try fewer letters, or a longer period." : "Numbers appear as recordings are indexed and previews are built."} /></td></tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="pager">
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
        <span className="muted">{total ? `${page * PER + 1}–${Math.min((page + 1) * PER, total)} of ${total}` : "0"}</span>
        <button disabled={(page + 1) * PER >= total} onClick={() => setPage(page + 1)}>Next ›</button>
      </div>
      <div className="muted small">
        Index start = the indexer first saw the file; index end = it passed its checks. Proxy start/end are the preview build; "waited" is time in the queue first.
        Numbers are kept after a recording leaves the 3-day index. Times are in this computer's time zone{sum ? `; day totals use ${sum.timezone}` : ""}. "≈" marks rows built from older data.
      </div>
    </div>
  );
}
