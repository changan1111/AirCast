import React, { useEffect, useRef, useState } from "react";
import { EmptyState, Skel, SkelRows } from "../components/States";
import { listDrafts } from "../drafts";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtBytes, fmtDate, fmtDur, Recording } from "../api";
import PageHead from "../components/PageHead";
import Icon from "../components/Icons";

const BADGE: Record<string, string> = { COMPLETE: "ok", UNSTABLE: "warn", INVALID: "bad", INCOMPLETE_SUSPECT: "bad", MISSING: "bad" };
const LABEL: Record<string, string> = { COMPLETE: "Ready", UNSTABLE: "Still recording", INVALID: "Invalid", INCOMPLETE_SUSPECT: "Incomplete", MISSING: "Missing from NAS" };
const PROXY_LABEL: Record<string, string> = { ready: "ready", none: "on demand", queued: "queued", processing: "building", failed: "failed" };
type Sort = "date" | "name" | "size";
type Range = "all" | "today" | "yesterday" | "week" | "custom";

const pad = (n: number) => String(n).padStart(2, "0");
const dayKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const addDays = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const daysAgo = (d: Date) => Math.round((startOfDay(new Date()).getTime() - startOfDay(d).getTime()) / 86400000);
const clock = (d: Date) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
/** "Today 06:30", "Yesterday 21:10", "Mon 14:00", "14 Dec 14:00". */
const when = (iso: string) => {
  const d = new Date(iso), n = daysAgo(d);
  if (n === 0) return `Today ${clock(d)}`;
  if (n === 1) return `Yesterday ${clock(d)}`;
  if (n > 1 && n < 7) return `${d.toLocaleDateString([], { weekday: "short" })} ${clock(d)}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${clock(d)}`;
};
const dayTitle = (iso: string) => {
  const d = new Date(iso), n = daysAgo(d);
  if (n === 0) return "Today";
  if (n === 1) return "Yesterday";
  return d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
};
/** A steady colour per recording, used behind (or instead of) the thumbnail. */
const tint = (id: number) => { const h = (id * 47) % 360; return `linear-gradient(135deg, hsl(${h} 52% 30%), hsl(${(h + 28) % 360} 58% 13%))`; };

export default function Library() {
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const startRange = sp.get("range");
  const [q, setQ] = useState(""), [range, setRange] = useState<Range>(startRange === "today" || startRange === "yesterday" || startRange === "week" ? startRange : "all"), [cFrom, setCFrom] = useState(""), [cTo, setCTo] = useState(""), [readyOnly, setReadyOnly] = useState(false);
  const state = readyOnly ? "COMPLETE" : "all";
  const today = new Date();
  const [from, to] = range === "today" ? [dayKey(today), dayKey(today)] : range === "yesterday" ? [dayKey(addDays(today, -1)), dayKey(addDays(today, -1))] : range === "week" ? [dayKey(addDays(today, -6)), dayKey(today)] : range === "custom" ? [cFrom, cTo] : ["", ""];
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<Sort>("date"), [order, setOrder] = useState<"asc" | "desc">("desc");
  const [view, setView] = useState<"list" | "thumb">(() => (localStorage.getItem("aircast.libraryView") as "list" | "thumb") || "thumb");
  const [data, setData] = useState<{ total: number; items: Recording[] }>({ total: 0, items: [] });
  const [err, setErr] = useState(""), [loaded, setLoaded] = useState(false);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const copyTimer = useRef<number | undefined>(undefined);
  const inProgress = new Set(listDrafts().map((d) => d.id));         // recordings with marks set in the editor, kept in this tab
  const per = view === "thumb" ? 24 : 25;

  useEffect(() => { try { localStorage.setItem("aircast.libraryView", view); } catch { /* ignore */ } }, [view]);
  useEffect(() => () => window.clearTimeout(copyTimer.current), []);

  const copyLocation = async (r: Recording) => {
    const location = r.folder || r.full_path || r.rel_path;
    let copied = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(location);
        copied = true;
      }
    } catch { /* try the fallback below */ }
    if (!copied) {
      const ta = document.createElement("textarea");
      ta.value = location;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      copied = document.execCommand("copy");
      ta.remove();
    }
    if (copied) {
      window.clearTimeout(copyTimer.current);
      setCopiedId(r.id);
      copyTimer.current = window.setTimeout(() => setCopiedId(null), 1600);
    }
  };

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

  const filtered = !!(q || range !== "all");
  const clearFilters = () => { setQ(""); setRange("all"); setCFrom(""); setCTo(""); setPage(0); };
  const pick = (r: Range) => { setRange(r); setPage(0); };
  const chip = (r: Range, label: string) => <button key={r} className={`fchip${range === r ? " on" : ""}`} aria-pressed={range === r} onClick={() => pick(r)}>{label}</button>;
  const empty = (
    <EmptyState icon="library" title={filtered ? "No recordings match" : "No recordings here yet"}
      hint={filtered ? "Try another word, or switch to All." : readyOnly ? "Finished recordings will appear here. Turn off “Ready only” to see ones that are still recording." : "Nothing has been found yet."}
      action={filtered ? <button onClick={clearFilters}>Show all recordings</button> : undefined} />
  );

  // Cards, grouped by day when the list is sorted by date.
  const card = (r: Recording) => {
    const ok = r.state === "COMPLETE", tone = BADGE[r.state];
    const note = ok && (r.proxy_status === "queued" || r.proxy_status === "processing") ? "Building preview" : ok && r.proxy_status === "failed" ? "Preview failed" : "";
    return (
      <div key={r.id} className={`thumbcard ${ok ? "click" : "dim"}`} tabIndex={ok ? 0 : undefined} role={ok ? "link" : undefined} aria-label={ok ? `Open ${r.filename}` : undefined} onKeyDown={onKey(r)} onMouseEnter={() => prefetch(r)} onMouseLeave={cancelPrefetch} onClick={() => openRec(r)} title={r.state_reasons?.join("; ")}>
        <div className="thumbimg" style={{ background: tint(r.id) }}>
          {r.proxy_status === "ready" && <img src={`/api/recordings/${r.id}/thumbnail`} loading="lazy" alt="" />}
          {ok && <span className="thumbplay" aria-hidden="true"><Icon name="play" /></span>}
          <span className={`thumbbadge ${tone === "ok" ? "" : tone}`}>{LABEL[r.state]}</span>
          {r.width && r.height && <span className="thumbformat">{r.width}×{r.height}</span>}
          {note && <span className="thumbnote">{note}</span>}
          <span className="thumbdur">{r.state === "UNSTABLE" ? "Recording…" : fmtDur(r.duration_s)}</span>
        </div>
        <div className="thumbmeta">
          <div className="thumbname" title={r.filename}>{r.filename}{inProgress.has(String(r.id)) && <span className="badge warn editing" title="Your marks and settings are kept. Click to continue.">✎ in progress</span>}</div>
          <div className="thumbsub"><span>{r.state === "UNSTABLE" ? "Now" : when(r.recorded_at)}</span><span>{fmtBytes(r.size_bytes)}</span></div>
          <div className="cardlocation" title={r.full_path || r.rel_path}>
            <span className="cardlocationpath mono">{r.folder || r.rel_path}</span>
            <button type="button" className="loccopy cardloccopy" title={`Copy location: ${r.folder || r.full_path || r.rel_path}`} aria-label={`Copy location ${r.folder || r.full_path || r.rel_path}`} onClick={(e) => { e.stopPropagation(); void copyLocation(r); }}>
              {copiedId === r.id ? "Copied" : "Copy"}
            </button>
          </div>
        </div>
      </div>
    );
  };
  const groups: { key: string; title: string; items: Recording[] }[] = [];
  if (sort === "date") for (const r of data.items) {
    const k = dayKey(new Date(r.recorded_at));
    const g = groups[groups.length - 1];
    if (g && g.key === k) g.items.push(r); else groups.push({ key: k, title: dayTitle(r.recorded_at), items: [r] });
  }

  return (
    <div>
      <PageHead title="Recordings" sub="Pick a finished recording to start a clip." />
      <div className="filters lib">
        <input placeholder="Search recordings…" aria-label="Search recordings" type="search" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
        <div className="fchips" role="group" aria-label="Recorded when">
          {chip("all", "All")}{chip("today", "Today")}{chip("yesterday", "Yesterday")}{chip("week", "Last 7 days")}{chip("custom", "Pick dates")}
        </div>
      </div>
      {range === "custom" && (
        <div className="rangebox">
          <label>From <input type="date" value={cFrom} onChange={(e) => { setCFrom(e.target.value); setPage(0); }} /></label>
          <label>To <input type="date" value={cTo} onChange={(e) => { setCTo(e.target.value); setPage(0); }} /></label>
        </div>
      )}
      <div className="libmeta">
        <span className="muted small">Sort by</span>
        <div className="seg">{sortBtn("date", "Date")}{sortBtn("name", "Name")}{sortBtn("size", "Size")}</div>
        <button className={`fchip${readyOnly ? " on" : ""}`} style={{ height: 34, fontSize: 13.5, padding: "0 14px" }} aria-pressed={readyOnly} onClick={() => { setReadyOnly(!readyOnly); setPage(0); }} title="Hide recordings that are still recording or have a problem">Ready only</button>
        <span className="muted small" aria-live="polite">{loaded ? `${data.total} recording${data.total === 1 ? "" : "s"}` : ""}</span>
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={view === "thumb" ? "active" : ""} aria-pressed={view === "thumb"} onClick={() => setView("thumb")}>Cards</button>
          <button className={view === "list" ? "active" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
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
                <td className="mono small loc" title={r.full_path || r.rel_path}>
                  <span className="locpath">{(r.folder || r.rel_path).replace(/([\\/])/g, "$1\u200b")}</span>
                  <button type="button" className="loccopy" title={`Copy location: ${r.folder || r.full_path || r.rel_path}`} aria-label={`Copy location ${r.folder || r.full_path || r.rel_path}`} onClick={(e) => { e.stopPropagation(); void copyLocation(r); }} onKeyDown={(e) => e.stopPropagation()}>
                    {copiedId === r.id ? "Copied" : "Copy"}
                  </button>
                </td>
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
        <div>
          {sort === "date"
            ? groups.map((g) => (
                <section key={g.key} className="daygroup" aria-label={g.title}>
                  <div className="dayhead">{g.title}<span className="muted">{g.items.length}</span></div>
                  <div className="thumbgrid">{g.items.map(card)}</div>
                </section>
              ))
            : <div className="thumbgrid">{data.items.map(card)}</div>}
          {!loaded && <div className="thumbgrid">{Array.from({ length: 8 }, (_, i) => <div key={i} className="thumbcard" aria-hidden="true"><Skel h={150} r={0} /><div className="thumbmeta"><Skel w="70%" /><Skel w="50%" style={{ marginTop: 8 }} /></div></div>)}</div>}
          {loaded && !data.items.length && <div>{empty}</div>}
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
