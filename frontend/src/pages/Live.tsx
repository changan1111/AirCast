import { useEffect, useRef, useState } from "react";
import { OkToast } from "../components/Feedback";
import { EmptyState } from "../components/States";
import { Link } from "react-router-dom";
import { api, ApiError, hasRole, fmtBytes, fmtDate, LiveDetail, LiveItem, PendingClip, Recording } from "../api";
import { useAuth } from "../auth";
import Markers from "./Markers";
import PageHead from "../components/PageHead";

const TC = /^\d{1,2}:\d{2}:\d{2}[:;.,]\d{2,3}$/;

function LivePlayer({ id, inTc, outTc, preset, onUse }: { id: number; inTc: string; outTc: string; preset: string; onUse: (which: "in" | "out", tc: string) => void }) {
  const [d, setD] = useState<LiveDetail | null>(null);
  const [idx, setIdx] = useState<number | null>(null);
  const [err, setErr] = useState(""), [made, setMade] = useState<number | null>(null), [cname, setCname] = useState("");
  const vref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const load = () => api<LiveDetail>("GET", `/api/live/${id}`).then(setD).catch((e) => setErr(e.message));
    load(); const iv = setInterval(load, 4000); return () => clearInterval(iv);
  }, [id]);
  const n = d ? d.segments.length : 0;
  useEffect(() => { if (idx === null && n > 0) setIdx(Math.max(0, n - 3)); }, [n, idx]);
  const seg = d && idx !== null ? d.segments[idx] : undefined;
  const ended = () => { if (d && idx !== null && idx + 1 < d.segments.length) setIdx(idx + 1); };
  const use = async (which: "in" | "out") => {
    const v = vref.current;
    if (!seg || !v) return;
    try { const r = await api<{ tc: string | null }>("GET", `/api/live/${id}/tc?seconds=${seg.start + v.currentTime}`); if (r.tc) onUse(which, r.tc); else setErr("The start timecode of this recording is not known yet."); }
    catch (e: any) { setErr(e.message); }
  };
  const currentTc = async () => {
    const v = vref.current;
    if (!seg || !v) return null;
    return (await api<{ tc: string | null }>("GET", `/api/live/${id}/tc?seconds=${seg.start + v.currentTime}`)).tc;
  };
  const instant = async () => {
    setErr(""); setMade(null);
    try { const r = await api<{ id: number }>("POST", `/api/live/${id}/clips`, { in_tc: inTc.trim(), out_tc: outTc.trim(), preset, name: cname || null }); setMade(r.id); }
    catch (e: any) { setErr(e.message); }
  };
  const tcOk = TC.test(inTc.trim()) && TC.test(outTc.trim());
  return (
    <div className="box">
      <div className="warnline">Preview only: it runs a few seconds behind the recording and its timecodes are approximate. The clip is made later from the finished file: check it.</div>
      {err && <div className="error" role="alert">{err}</div>}
      {seg
        ? <video ref={vref} key={seg.name} src={`/api/live/${id}/seg/${seg.name}`} controls autoPlay playsInline onEnded={ended} style={{ width: "100%", maxHeight: 360, background: "#000" }} />
        : <div className="muted">Waiting for the first part of the preview (usually 15 to 20 seconds after the recording starts).</div>}
      {d && n > 0 && <>
        <input type="range" min={0} max={n - 1} value={idx ?? 0} onChange={(e) => setIdx(Number(e.target.value))} style={{ width: "100%" }} />
        <div className="muted small">Recorded until {d.viewable_until_tc || `${Math.floor(d.viewable_until_s / 60)}:${String(Math.floor(d.viewable_until_s % 60)).padStart(2, "0")} into the file`}{d.running ? " · still recording" : " · recording stopped"}</div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
          <button onClick={() => setIdx(Math.max(0, (idx ?? 0) - 15))}>◀ 1 min</button>
          <button onClick={() => setIdx(n - 1)}>Latest</button>
          <button onClick={() => use("in")}>Use this time as In</button>
          <button onClick={() => use("out")}>Use this time as Out</button>
        </div>
        <Markers id={id} currentTc={currentTc} onUse={onUse} />
        <div className="pubbox">
          <b>Instant clip</b>
          <div className="muted small">Made in seconds from the live capture (In {inTc || "--"} → Out {outTc || "--"}, {preset === "vertical" ? "9:16" : preset === "square" ? "1:1" : "16:9"}; set them above). {d?.mode === "copy" ? <>It keeps the <b>original picture and sound</b> (no extra quality loss). </> : <>It is cut from a re-encoded copy, so it is a little softer. </>}It is marked <b>provisional</b>: when the recording ends, AirCast also cuts the same frames from the finished file and links it. The Out point must already be inside the preview.</div>
          <input value={cname} placeholder="Name (optional)" maxLength={200} onChange={(e) => setCname(e.target.value)} />
          <button className="primary" disabled={!tcOk} onClick={instant}>Make clip now</button>
          {made && <div className="okbox">Clip #{made} is being made. <Link to="/exports">Open Exports</Link></div>}
        </div>
      </>}
    </div>);
}

export default function Live() {
  const { user } = useAuth();
  const canMake = hasRole(user, "admin", "editor");
  const [growing, setGrowing] = useState<Recording[]>([]);
  const [items, setItems] = useState<PendingClip[]>([]);
  const [f, setF] = useState({ rec: "", inTc: "", outTc: "", untilEnd: false, instant: true, preset: "landscape", name: "" });
  const [err, setErr] = useState(""), [ok, setOk] = useState("");
  const [live, setLive] = useState<LiveItem[]>([]);
  const [recordAll, setRecordAll] = useState(true);
  const [watch, setWatch] = useState<number | null>(null);

  const load = () => {
    api<{ items: LiveItem[]; record_all: boolean }>("GET", "/api/live").then((d) => { setLive(d.items); setRecordAll(d.record_all); }).catch(() => {});
    api<{ items: Recording[] }>("GET", "/api/recordings?state=UNSTABLE&limit=100").then((d) => setGrowing(d.items)).catch((e) => setErr(e.message));
    api<{ items: PendingClip[] }>("GET", "/api/pending-clips").then((d) => setItems(d.items)).catch((e) => setErr(e.message));
  };
  useEffect(() => { load(); const iv = setInterval(load, 5000); return () => clearInterval(iv); }, []);

  const liveAct = async (id: number, what: "start" | "stop") => { setErr(""); try { await api("POST", `/api/live/${id}/${what}`); load(); } catch (e: any) { setErr(e.message); } };
  // In selection mode an instant clip needs a recording that has been started.
  const canInstant = recordAll || live.some((r) => String(r.id) === f.rec && r.selected);

  const valid = f.rec !== "" && TC.test(f.inTc.trim()) && (f.untilEnd || TC.test(f.outTc.trim()));
  const submit = async () => {
    setErr(""); setOk("");
    let instant = f.instant && !f.untilEnd && canInstant;
    try {
      if (instant) {
        // Out already captured: make the clip now, nothing is saved to wait for. Only a future Out becomes a request.
        try {
          const r = await api<{ id: number }>("POST", `/api/live/${f.rec}/clips`, { in_tc: f.inTc.trim(), out_tc: f.outTc.trim(), preset: f.preset, name: f.name || null });
          setOk(`Clip #${r.id} is being made now. Open Exports.`); setF({ ...f, inTc: "", outTc: "", name: "" }); load(); return;
        } catch (e: any) {
          if (!(e instanceof ApiError && e.status === 409)) throw e;
          if (e.code !== "not_captured_yet" && !/has not started/.test(e.message)) instant = false;
        }
      }
      await api("POST", "/api/pending-clips", { recording_id: Number(f.rec), in_tc: f.inTc.trim(), out_tc: f.untilEnd ? null : f.outTc.trim(), until_end: f.untilEnd, instant, preset: f.preset, name: f.name || null });
      setOk(instant ? "Out is not captured yet. AirCast will make the clip by itself as soon as it is." : "Saved. AirCast will make the clip by itself when the recording is finished and checked."); setF({ ...f, inTc: "", outTc: "", name: "" }); load();
    } catch (e: any) { setErr(e.message); }
  };
  const cancel = async (id: number) => { setErr(""); try { await api("POST", `/api/pending-clips/${id}/cancel`); load(); } catch (e: any) { setErr(e.message); } };

  return (
    <div>
      <PageHead title="Live recordings" sub="Clip from a recording that is still being written." />
      <div className="box">If the Out point is already captured, the clip is made now. If it is still to come, AirCast waits for it by itself.
        A final-quality version is cut from the <b>finished</b> file later.</div>
      {err && <div className="error" role="alert">{err}</div>}<OkToast text={ok} />
      <h3>Recording now</h3>
      {!recordAll && live.length > 0 && <div className="muted small">Choose which recordings to record live. Nothing is captured until you press Start.</div>}
      {!live.length && <div className="muted">No recording is being written right now.</div>}
      <div className="livegrid">
      {live.map((r) => (
        <div key={r.id} className={`livecard${recordAll ? (r.preview ? " on" : "") : r.selected ? " on" : ""}${watch === r.id ? " watching" : ""}`}>
          <span className="tally" /><b>{r.filename}</b> <span className="muted small">{fmtBytes(r.size_bytes)} · first seen {fmtDate(r.first_seen)}{r.viewable_until_tc ? ` · preview up to ${r.viewable_until_tc}` : ""}</span>
          <div style={{ marginTop: 6, display: "flex", gap: 8 }}>
            <button disabled={!r.preview && r.segments === 0} onClick={() => setWatch(watch === r.id ? null : r.id)}>{watch === r.id ? "Close preview" : r.segments || r.preview ? "Watch live preview" : "No preview"}</button>
            <button onClick={() => setF({ ...f, rec: String(r.id) })}>Clip this recording</button>
            {!recordAll && canMake && (r.selected
              ? <button onClick={() => liveAct(r.id, "stop")}>Stop live recording</button>
              : <button className="primary" onClick={() => liveAct(r.id, "start")}>Start live recording</button>)}
          </div>
          {watch === r.id && <LivePlayer id={r.id} inTc={f.inTc} outTc={f.outTc} preset={f.preset} onUse={(which, tcv) => setF({ ...f, rec: String(r.id), ...(which === "in" ? { inTc: tcv } : { outTc: tcv, untilEnd: false }) })} />}
        </div>))}
      </div>
      <h3>Make a clip</h3>
      {canMake && (
        <div className="pubbox formcard">
          <label>Recording being written now
            <select value={f.rec} onChange={(e) => setF({ ...f, rec: e.target.value })}>
              <option value="">{growing.length ? "Choose…" : "No recording is being written right now"}</option>
              {growing.map((r) => <option key={r.id} value={r.id}>{r.filename} · {fmtBytes(r.size_bytes)} · {fmtDate(r.recorded_at)}</option>)}
            </select></label>
          <label>In timecode (HH:MM:SS:FF)<input className="mono" value={f.inTc} placeholder="10:15:30:00" onChange={(e) => setF({ ...f, inTc: e.target.value })} /></label>
          <label className="check"><input type="checkbox" checked={f.untilEnd} onChange={(e) => setF({ ...f, untilEnd: e.target.checked, instant: e.target.checked ? false : f.instant })} /> Until the recording ends</label>
          {!f.untilEnd && <label>Out timecode (the last frame to include)<input className="mono" value={f.outTc} placeholder="10:16:10:00" onChange={(e) => setF({ ...f, outTc: e.target.value })} /></label>}
          {!f.untilEnd && <label className="check"><input type="checkbox" checked={f.instant && canInstant} disabled={!canInstant} onChange={(e) => setF({ ...f, instant: e.target.checked })} /> Instant: make it now if Out is already captured, otherwise as soon as it is (the final-quality version follows when the recording ends){!canInstant ? " — start live recording for this file first" : ""}</label>}
          <label>Format<select value={f.preset} onChange={(e) => setF({ ...f, preset: e.target.value })}><option value="landscape">16:9 landscape</option><option value="vertical">9:16 vertical</option><option value="square">1:1</option></select></label>
          <label>Name (optional)<input value={f.name} maxLength={200} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          <button className="primary" disabled={!valid} onClick={submit}>{f.instant && canInstant && !f.untilEnd ? "Make clip" : "Make this clip when the recording ends"}</button>
        </div>
      )}
      <h3>Requests</h3>
      <table className="grid"><thead><tr><th scope="col">Recording</th><th scope="col">Range</th><th scope="col">Status</th><th scope="col"></th></tr></thead><tbody>
        {items.map((p) => (
          <tr key={p.id}>
            <td>{p.recording}<div className="muted small">{p.created_by_name}, {fmtDate(p.created_at)}</div></td>
            <td className="mono">{p.in_tc} → {p.until_end ? "end of recording" : p.out_tc}<div className="muted small">{p.instant ? "instant · " : ""}{p.preset === "vertical" ? "9:16" : p.preset === "square" ? "1:1" : "16:9"}</div></td>
            <td><span className={`badge ${p.state === "created" ? "ok" : p.state === "failed" ? "bad" : p.state === "waiting" ? "warn" : "muted"}`}>{p.state}</span><div className="muted small">{p.message}</div></td>
            <td className="actions">{p.export_id && <Link to={`/exports/${p.export_id}`}>Open export #{p.export_id}</Link>} {p.state === "waiting" && canMake && <button onClick={() => cancel(p.id)}>Cancel</button>}</td>
          </tr>))}
        {!items.length && <tr><td colSpan={4}><EmptyState icon="live" title="No requests yet" hint="Fill in the form above. AirCast will make the clip when the recording is finished." /></td></tr>}
      </tbody></table>
    </div>
  );
}
