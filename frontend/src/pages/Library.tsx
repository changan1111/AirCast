import React, { useEffect, useRef, useState } from "react";
import { EmptyState, Skel, SkelRows } from "../components/States";
import { listDrafts } from "../drafts";
import { useNavigate } from "react-router-dom";
import { api, fmtBytes, fmtDate, fmtDur, Recording } from "../api";
import PageHead from "../components/PageHead";

const BADGE: Record<string, string> = { COMPLETE: "ok", UNSTABLE: "warn", INVALID: "bad", INCOMPLETE_SUSPECT: "bad", MISSING: "bad" };
const LABEL: Record<string, string> = { COMPLETE: "Complete", UNSTABLE: "Still recording / not stable", INVALID: "Invalid", INCOMPLETE_SUSPECT: "Incomplete", MISSING: "Missing from NAS" };
const PROXY_LABEL: Record<string, string> = { ready: "ready", none: "on demand", queued: "queued", processing: "building", failed: "failed" };
type Sort = "date" | "name" | "size";

export default function Library() {
  const nav = useNavigate();
  const [q, setQ] = useState(""), [from, setFrom] = useState(""), [to, setTo] = useState(""), [state, setState] = useState("COMPLETE");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<Sort>("date"), [order, setOrder] = useState<"asc" | "desc">("desc");
  const [view, setView] = useState<"list" | "thumb">(() => (localStorage.getItem("aircast.libraryView") as "list" | "thumb") || "list");
  const [data, setData] = useState<{ total: number; items: Recording[] }>({ total: 0, items: [] });
  const [err, setErr] = useState(""), [loaded, setLoaded] = useState(false);
  const inProgress = new Set(listDrafts().map((d) => d.id));         // recordings with marks set in the editor, kept in this tab
  const per = view === "thumb" ? 24 : 25;

  useEffect(() => { try { localStorage.setItem("aircast.libraryView", view); } catch { /* ignore */ } }, [view]);

  useEffect(() => {
    let alive = true;
    const load = () => {
      const p = new URLSearchParams({ state, limit: String(per), offset: String(page * per), sort, order });
      if (q) p.set("q", q);
      if (from) p.set("date_from", from);
      if (to) p.set("date_to", to);
      api<{ total: number; items: Recording[] }>("GET", `/api/recordings?${p}`).then((d) => { if (alive) { setData(d); setErr(""); setLoaded(true); } }).catch((e) => alive && setErr(e.message));
    };
    const t0 = setTimeout(load, q ? 250 : 0);
    const iv = setInterval(load, 15000);
    return () => { alive = false; clearTimeout(t0); clearInterval(iv); };
  }, [q, from, to, state, page, sort, order, per]);

  // Start a recording's preview when the pointer rests on its row/card, so it is often ready by the time it is opened.
  const hoverT = useRef<number | undefined>(undefined);
  const openRec = (r: Recording) => r.state === "COMPLETE" && nav(`/rec/${r.id}`);
  const onKey = (r: Recording) => (e: React.KeyboardEvent) => { if (e.key === "Enter" || (e.key === " " && e.target === e.currentTarget)) { e.preventDefault(); openRec(r); } };
  const prefetch = (r: Recording) => {
    window.clearTimeout(hoverT.current);
    if (r.state !== "COMPLETE" || r.proxy_status !== "none") return;
    hoverT.current = window.setTimeout(() => { api("POST", `/api/recordings/${r.id}/proxy`).catch(() => undefined); }, 600);
  };
  const cancelPrefetch = () => window.clearTimeout(hoverT.current);

  const sortBtn = (key: Sort, label: string) => (
    <button className={sort === key ? "active" : ""} aria-pressed={sort === key} onClick={() => { if (sort === key) setOrder(order === "asc" ? "desc" : "asc"); else { setSort(key); setOrder(key === "name" ? "asc" : "desc"); } setPage(0); }}>
      {label}{sort === key ? (order === "asc" ? " \u25B2" : " \u25BC") : ""}
    </button>
  );

  const filtered = !!(q || from || to);
  const clearFilters = () => { setQ(""); setFrom(""); setTo(""); setPage(0); };
  const empty = (
    <EmptyState icon="library" title={filtered ? "No recordings match" : "No recordings here yet"}
      hint={filtered ? "Try a different word or a wider date range." : state === "COMPLETE" ? "Finished recordings will appear here. To see ones that are still recording, choose “Everything” in the box above." : "Nothing has been found yet."}
      action={filtered ? <button onClick={clearFilters}>Clear filters</button> : undefined} />
  );

  return (
    <div>
      <PageHead title="Recordings" sub="Pick a finished recording, mark In and Out, and export a social-ready clip." />
      <div className="filters">
        <input placeholder="Search recording name… (any word, any order)" aria-label="Search recordings" type="search" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
        <label>From <input type="date" value={from} onChange={(e) => { setFrom(e.target.value); setPage(0); }} /></label>
        <label>To <input type="date" value={to} onChange={(e) => { setTo(e.target.value); setPage(0); }} /></label>
        <select aria-label="Which recordings to show" value={state} onChange={(e) => { setState(e.target.value); setPage(0); }}>
          <option value="COMPLETE">Completed recordings only</option>
          <option value="all">Everything (incl. unstable / invalid)</option>
        </select>
        {filtered && <button onClick={clearFilters}>Clear filters</button>}
      </div>
      <div className="btnrow">
        <span className="muted small">Sort by</span>
        <div className="seg">{sortBtn("name", "Name")}{sortBtn("size", "Size")}{sortBtn("date", "Date")}</div>
        <span className="muted small" aria-live="polite">{loaded ? `${data.total} recording${data.total === 1 ? "" : "s"}` : ""}</span>
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
          <button className={view === "thumb" ? "active" : ""} aria-pressed={view === "thumb"} onClick={() => setView("thumb")}>Thumbnails</button>
        </div>
      </div>
      {err && <div className="error" role="alert">{err}</div>}

      {view === "list" ? (
        <table className="grid">
          <thead><tr><th scope="col">Recording</th><th scope="col">Location</th><th scope="col">Recorded</th><th scope="col">Duration</th><th scope="col">Size</th><th scope="col">Format</th><th scope="col">Start TC</th><th scope="col">Status</th><th scope="col">Preview</th></tr></thead>
          <tbody>
            {data.items.map((r) => (
              <tr key={r.id} className={r.state === "COMPLETE" ? "click" : "dim"} tabIndex={r.state === "COMPLETE" ? 0 : undefined} onKeyDown={onKey(r)} onFocus={() => prefetch(r)} onBlur={cancelPrefetch} onMouseEnter={() => prefetch(r)} onMouseLeave={cancelPrefetch} onClick={() => r.state === "COMPLETE" && nav(`/rec/${r.id}`)} title={r.state_reasons?.join("; ")}>
                <td>{r.filename}{inProgress.has(String(r.id)) && <span className="badge warn editing" title="Your marks and settings are kept. Click to continue.">✎ in progress</span>}</td>
                <td className="mono small loc">{r.rel_path}</td>
                <td className="nw">{fmtDate(r.recorded_at)}</td>
                <td className="nw">{fmtDur(r.duration_s)}</td>
                <td className="nw">{fmtBytes(r.size_bytes)}</td>
                <td className="nw">{r.width && r.fps_num ? `${r.width}\u00d7${r.height} ${(r.fps_num / (r.fps_den || 1)).toFixed(2)}${r.interlaced ? "i" : "p"}` : "-"}</td>
                <td className="mono nw">{r.start_tc || "-"}</td>
                <td><span className={`badge ${BADGE[r.state]}`}>{LABEL[r.state]}</span>{r.state !== "COMPLETE" && <div className="muted small">{r.state_reasons?.[0]}</div>}</td>
                <td>{r.state === "COMPLETE" ? <span className={`badge ${r.proxy_status === "ready" ? "ok" : r.proxy_status === "failed" ? "bad" : r.proxy_status === "none" ? "muted" : "warn"}`}>{PROXY_LABEL[r.proxy_status] || r.proxy_status}</span> : ""}</td>
              </tr>
            ))}
            {!loaded && <SkelRows rows={8} cols={9} />}
            {loaded && !data.items.length && <tr><td colSpan={9}>{empty}</td></tr>}
          </tbody>
        </table>
      ) : (
        <div className="thumbgrid">
          {data.items.map((r) => (
            <div key={r.id} className={`thumbcard ${r.state === "COMPLETE" ? "click" : "dim"}`} tabIndex={r.state === "COMPLETE" ? 0 : undefined} role={r.state === "COMPLETE" ? "link" : undefined} onKeyDown={onKey(r)} onMouseEnter={() => prefetch(r)} onMouseLeave={cancelPrefetch} onClick={() => r.state === "COMPLETE" && nav(`/rec/${r.id}`)} title={r.state_reasons?.join("; ")}>
              <div className="thumbimg">
                {r.proxy_status === "ready" ? <img src={`/api/recordings/${r.id}/thumbnail`} loading="lazy" alt="" /> : <div className="thumbplaceholder">{r.proxy_status === "none" ? "preview on demand" : PROXY_LABEL[r.proxy_status] || r.proxy_status}</div>}
                <span className={`badge ${BADGE[r.state]} thumbbadge`}>{LABEL[r.state]}</span>
              </div>
              <div className="thumbmeta">
                <div className="thumbname" title={r.filename}>{r.filename}{inProgress.has(String(r.id)) && <span className="badge warn editing">✎ in progress</span>}</div>
                <div className="mono small thumbpath" title={r.rel_path}>{r.rel_path}</div>
                <div className="muted small">{fmtDate(r.recorded_at)} · {fmtDur(r.duration_s)} · {fmtBytes(r.size_bytes)}</div>
              </div>
            </div>
          ))}
          {!loaded && Array.from({ length: 8 }, (_, i) => <div key={i} className="thumbcard" aria-hidden="true"><Skel h={150} r={0} /><div className="thumbmeta"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}
          {loaded && !data.items.length && <div style={{ gridColumn: "1 / -1" }}>{empty}</div>}
        </div>
      )}

      <div className="pager">
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
        <span className="muted">{data.total ? `${page * per + 1}\u2013${Math.min((page + 1) * per, data.total)} of ${data.total}` : "0"}</span>
        <button disabled={(page + 1) * per >= data.total} onClick={() => setPage(page + 1)}>Next ›</button>
      </div>
    </div>
  );
}
