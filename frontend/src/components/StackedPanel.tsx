import { useCallback, useEffect, useRef, useState } from "react";
import { api, Chunk, Recording, StackConfig, Timeline } from "../api";
import FrameStrip from "./FrameStrip";
import MpvOpen from "./MpvOpen";
import { framesToTc, fpsValue, tcToAbsolute } from "../timecode";

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
const VW = 270, VH = 480, SW = 480, SH = 270;   // preview canvas: 1/4 of 1080x1920 (vertical) or of 1920x1080 (side)
const MIN_TOP = 10, MIN_TEXT = 4, MIN_BOTTOM = 10, MAX_TOP = 75, MAX_TEXT = 45;
const TEXT_COLORS = ["#ffffff", "#ffe600", "#ff3b30", "#ff9500", "#34c759", "#00d4ff", "#000000"];
const BG_COLORS = ["#5b2fd1", "#b30000", "#0b3d91", "#111111", "#0a7a3b", "#e67e00"];
const SIZES: [string, number][] = [["S", 0.7], ["M", 1], ["L", 1.4], ["XL", 1.9]];
const FONT = `"Noto Sans Tamil","Nirmala UI","Noto Sans",sans-serif`;

export const DEFAULT_STACK: StackConfig = {
  layout: "vertical", pane: "right", left_pct: 56, split_pct: 50,
  top_pct: 34, text_pct: 12, top_fit: "fit", top_x: 0.5, top_y: 0.5, top_inset: 5, bottom_fit: "fit", bottom_x: 0.5, bottom_y: 0.5, bottom_inset: 0,
  audio: "a", mix_b_gain: 0.7, text: "", text_lines: [{ text: "", color: "#ffffff", size: 1 }], text_align: "center",
  text_color: "#ffffff", bg_color: "#5b2fd1", bg_color2: null,
};

/** The bottom clip: one range of one recording, chosen and marked in the left column. */
export interface ClipB {
  rid: number; filename: string; gen: number; chunkStart: number; fpsNum: number; fpsDen: number; nFrames: number; aspect: number;
  proxyReady: boolean; inF: number | null; outF: number | null;        // absolute frames; outF = last INCLUDED frame
}
export const bFrames = (b: ClipB | null) => (b && b.inF !== null && b.outF !== null && b.outF >= b.inF ? b.outF - b.inF + 1 : 0);
type VRef = { current: HTMLVideoElement | null };
export interface BCtl { cur: number; seek: (abs: number, play?: boolean) => void; fps: number }

/** Frame-exact position and seeking of the bottom clip's player (same rule as the main editor: frame = floor(time * fps)). */
export function useClipB(b: ClipB | null, bref: VRef): BCtl {
  const fps = b ? fpsValue({ num: b.fpsNum, den: b.fpsDen }) : 25;
  const [cur, setCur] = useState(0);
  const live = useRef(b);
  live.current = b;
  const seek = useCallback((abs: number, play = false) => {
    const v = bref.current, bb = live.current; if (!v || !bb) return;
    abs = clamp(Math.round(abs), bb.chunkStart, bb.chunkStart + bb.nFrames - 1);
    if (!play) v.pause();
    v.currentTime = (abs - bb.chunkStart + 0.5) / fps;
    setCur(abs);
  }, [fps, bref]);
  useEffect(() => {
    const v = bref.current; if (!v || !b) return;
    const upd = () => { const bb = live.current; if (bb) setCur(bb.chunkStart + clamp(Math.floor(v.currentTime * fps + 1e-3), 0, bb.nFrames - 1)); };
    v.addEventListener("seeked", upd); v.addEventListener("timeupdate", upd);
    return () => { v.removeEventListener("seeked", upd); v.removeEventListener("timeupdate", upd); };
  }, [b?.rid, b?.proxyReady, fps, bref]);   // eslint-disable-line react-hooks/exhaustive-deps
  return { cur, seek, fps };
}

// =====================================================================================================  LEFT: the bottom clip's player
interface PlayerProps { b: ClipB | null; setB: (b: ClipB | null | ((p: ClipB | null) => ClipB | null)) => void; bref: VRef; ctl: BCtl }

export function ClipBPlayer({ b, setB, bref, ctl }: PlayerProps) {
  const [q, setQ] = useState(""), [results, setResults] = useState<Recording[]>([]), [err, setErr] = useState("");
  const [picking, setPicking] = useState(!b);
  const barRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [recB, setRecB] = useState<Recording | null>(null);      // needed by "Open in mpv"
  useEffect(() => {
    let alive = true;
    setRecB(null);
    if (b) api<Recording>("GET", `/api/recordings/${b.rid}`).then((r) => { if (alive) setRecB(r); }).catch(() => { /* the mpv button stays hidden */ });
    return () => { alive = false; };
  }, [b?.rid]);   // eslint-disable-line react-hooks/exhaustive-deps
  const tcB = (n: number | null) => (n === null || !b ? "—" : framesToTc(n, { num: b.fpsNum, den: b.fpsDen }, false));

  useEffect(() => {
    if (!picking) return;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ state: "COMPLETE", limit: "6", sort: "date", order: "desc" });
      if (q) p.set("q", q);
      api<{ items: Recording[] }>("GET", `/api/recordings?${p}`).then((d) => setResults(d.items)).catch((e) => setErr(e.message));
    }, q ? 250 : 0);
    return () => clearTimeout(t);
  }, [q, picking]);

  const pick = async (r: Recording) => {
    setErr("");
    try {
      const t = await api<Timeline>("GET", `/api/recordings/${r.id}/timeline`);
      const ch = t.chunks.find((c) => c.recording_id === r.id) || t.chunks[0];
      setB({ rid: r.id, filename: r.filename, gen: ch.generation, chunkStart: ch.start, fpsNum: t.fps_num, fpsDen: t.fps_den, nFrames: ch.n_frames,
             aspect: t.display_aspect || 16 / 9, proxyReady: ch.proxy_status === "ready" && ch.frames_exact, inF: null, outF: null });
      setPicking(false);
      if (ch.proxy_status !== "ready") api("POST", `/api/recordings/${r.id}/proxy`).catch(() => {});
    } catch (e: any) { setErr(e.message); }
  };
  useEffect(() => {      // wait for the preview file of the bottom clip
    if (!b || b.proxyReady) return;
    const iv = setInterval(async () => {
      try {
        const t = await api<Timeline>("GET", `/api/recordings/${b.rid}/timeline`);
        const ch = t.chunks.find((c) => c.recording_id === b.rid);
        if (ch && ch.proxy_status === "ready" && ch.frames_exact) setB((p) => (p && p.rid === b.rid ? { ...p, proxyReady: true, gen: ch.generation } : p));
      } catch { /* keep waiting */ }
    }, 4000);
    return () => clearInterval(iv);
  }, [b?.rid, b?.proxyReady]);   // eslint-disable-line react-hooks/exhaustive-deps

  const [typed, setTyped] = useState({ in: "", out: "", go: "" });
  useEffect(() => { setTyped((t) => ({ ...t, in: b && b.inF !== null ? tcB(b.inF) : "", out: b && b.outF !== null ? tcB(b.outF) : "" })); }, [b?.rid, b?.inF, b?.outF]);   // eslint-disable-line react-hooks/exhaustive-deps
  const commitTc = (kind: "in" | "out" | "go") => {
    const s = typed[kind];
    if (!b || !s) return;
    const a = tcToAbsolute(s, { num: b.fpsNum, den: b.fpsDen }, false, b.chunkStart, b.chunkStart + b.nFrames);
    if (a === null) { setErr(`“${s}” is not a valid timecode inside this recording`); return; }
    setErr("");
    if (kind === "in") setB({ ...b, inF: a }); else if (kind === "out") setB({ ...b, outF: a }); else setTyped((t) => ({ ...t, go: "" }));
    ctl.seek(a);
  };
  const tcInput = (kind: "in" | "out" | "go") => (
    <input className="tc mono" value={typed[kind]} placeholder="HH:MM:SS:FF" aria-label={`Video B ${kind} timecode`} onChange={(e) => setTyped({ ...typed, [kind]: e.target.value })}
      onKeyDown={(e) => e.key === "Enter" && commitTc(kind)} onBlur={() => kind !== "go" && b && typed[kind] !== tcB(kind === "in" ? b.inF : b.outF) && commitTc(kind)} />
  );

  const scrub = (e: React.PointerEvent) => {
    if (!b || !barRef.current) return;
    const r = barRef.current.getBoundingClientRect();
    ctl.seek(b.chunkStart + Math.round(clamp((e.clientX - r.left) / r.width, 0, 1) * (b.nFrames - 1)));
  };
  const pct = (abs: number) => (b ? `${((abs - b.chunkStart) / b.nFrames) * 100}%` : "0%");
  const fps1 = Math.round(ctl.fps);
  const marksOk = !!b && b.inF !== null && b.outF !== null && b.outF >= b.inF;

  return (
    <div className="bblock">
      <div className="clabel">Video B{b && !picking ? <> · <span className="muted bname" title={b.filename}>{b.filename}</span> <button onClick={() => setPicking(true)}>Change clip</button></> : null}</div>
      {picking && (<>
        <input placeholder="Search your recordings for the bottom clip…" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="stkresults">{results.map((r) => (
          <button key={r.id} className={b?.rid === r.id ? "active" : ""} onClick={() => pick(r)} title={r.filename}>{r.filename}</button>))}</div>
        {err && <div className="error">{err}</div>}
      </>)}
      {b && (b.proxyReady ? (<>
        <div className="videobox" ref={boxRef} style={{ aspectRatio: String(b.aspect || 16 / 9) }}>
          <video ref={bref} key={`${b.rid}-${b.gen}`} src={`/api/recordings/${b.rid}/proxy?g=${b.gen}`} preload="auto" playsInline
            onLoadedMetadata={() => ctl.seek(b.chunkStart)} onClick={() => { const v = bref.current; if (v) (v.paused ? v.play() : v.pause()); }} />
          <div className="overlay mono">{tcB(ctl.cur)}</div>
        </div>
        <div className="btnrow" style={{ flexWrap: "wrap", alignItems: "center", marginBottom: 6 }}>
          <button className="ghost" onClick={() => boxRef.current?.requestFullscreen?.()} title="Full screen (Esc to leave)">⛶ Full screen</button>
          {recB && recB.id === b.rid && <MpvOpen key={b.rid} rec={recB} chunk={{ recording_id: b.rid, start: b.chunkStart } as Chunk} cur={ctl.cur} fps={ctl.fps} />}
        </div>
        <div className="transport">
          <button onClick={() => ctl.seek(ctl.cur - fps1)}>⏪ 1s</button><button onClick={() => ctl.seek(ctl.cur - 1)}>◀ 1f</button>
          <button className="primary" onClick={() => { const v = bref.current; if (v) (v.paused ? v.play() : v.pause()); }}>▶ Play / ❚❚</button>
          <button onClick={() => ctl.seek(ctl.cur + 1)}>1f ▶</button><button onClick={() => ctl.seek(ctl.cur + fps1)}>1s ⏩</button>
          <span className="spacer" /><span className="mono big">{tcB(ctl.cur)}</span>
          <span className="muted"> frame {ctl.cur - b.chunkStart} of {b.nFrames}</span>
        </div>
        <div className="timeline" ref={barRef} onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture?.(e.pointerId); scrub(e); }} onPointerMove={(e) => e.buttons === 1 && scrub(e)}>
          {marksOk && <div className="range" style={{ left: pct(b.inF!), width: `${((b.outF! + 1 - b.inF!) / b.nFrames) * 100}%` }} />}
          {b.inF !== null && <div className="mark in" style={{ left: pct(b.inF) }} />}
          {b.outF !== null && <div className="mark out" style={{ left: pct(b.outF + 1) }} />}
          <div className="playhead" style={{ left: pct(ctl.cur) }} />
        </div>
        <FrameStrip key={b.rid} rid={b.rid} gen={b.gen} startFrame={b.chunkStart} nFrames={b.nFrames} fps={ctl.fps} cur={ctl.cur} tc={tcB} onPick={(abs) => ctl.seek(abs)} />
        <div className="marks">
          <div><button onClick={() => setB({ ...b, inF: ctl.cur })}>Set In</button> {tcInput("in")} <button disabled={b.inF === null} onClick={() => b.inF !== null && ctl.seek(b.inF)}>Go</button></div>
          <div><button onClick={() => setB({ ...b, outF: ctl.cur })}>Set Out</button> {tcInput("out")} <button disabled={b.outF === null} onClick={() => b.outF !== null && ctl.seek(b.outF)}>Go</button></div>
          <div>Go to timecode {tcInput("go")}</div>
          <div><button onClick={() => setB({ ...b, inF: null, outF: null })}>Clear marks</button></div>
        </div>
        {err && !picking && <div className="error" role="alert">{err}</div>}
        {b.inF !== null && b.outF !== null && b.outF < b.inF && <div className="error">Out is before In.</div>}
      </>) : <div className="muted small">Preparing the preview of {b.filename}…</div>)}
    </div>
  );
}

// =====================================================================================================  RIGHT: layout, text, sound
type Overflow = { ox: number; oy: number };

type Rect = { x: number; y: number; w: number; h: number };

function drawBand(ctx: CanvasRenderingContext2D, v: HTMLVideoElement | null, r: Rect, fit: string, cx: number, cy: number, insetPct: number, plain = false): Overflow {
  const { x, y, w, h } = r;
  ctx.save();
  ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip();
  ctx.fillStyle = "#111"; ctx.fillRect(x, y, w, h);
  let ov: Overflow = { ox: 0, oy: 0 };
  if (v && v.videoWidth && v.readyState >= 2) {
    const vw = v.videoWidth, vh = v.videoHeight;
    const cover = Math.max(w / vw, h / vh);
    if (fit === "fill") {
      const dw = vw * cover, dh = vh * cover;
      ctx.drawImage(v, x - (dw - w) * cx, y - (dh - h) * cy, dw, dh);
      ov = { ox: dw - w, oy: dh - h };
    } else {
      if (!plain) {                                                     // news layouts: whole picture on black, no blurred copy
        const f = ctx as any;
        if ("filter" in f) f.filter = "blur(7px) brightness(0.92)";
        const bw = vw * cover, bh = vh * cover;
        ctx.drawImage(v, x + (w - bw) / 2, y + (h - bh) / 2, bw, bh);
        if ("filter" in f) f.filter = "none";
      }
      const m = plain ? 0 : Math.round((h * insetPct) / 100);                       // same rule as the export: a % of the row height on every side
      const sc = Math.min((w - 2 * m) / vw, (h - 2 * m) / vh), dw = vw * sc, dh = vh * sc;
      ctx.drawImage(v, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
    }
  } else {
    ctx.fillStyle = "#777"; ctx.font = "12px sans-serif"; ctx.textAlign = "center"; ctx.fillText("no clip yet", x + w / 2, y + h / 2);
  }
  ctx.restore();
  return ov;
}

function drawText(ctx: CanvasRenderingContext2D, cfg: StackConfig, r: Rect) {
  const { x: x0, y, w, h } = r;
  const g = ctx.createLinearGradient(0, y, 0, y + h);
  g.addColorStop(0, cfg.bg_color); g.addColorStop(1, cfg.bg_color2 || cfg.bg_color);
  ctx.fillStyle = g; ctx.fillRect(x0, y, w, h);
  const items = cfg.text_lines.filter((l) => l.text.trim());
  if (!items.length) return;
  const padX = w * 0.05, padY = h * 0.1;
  let size = Math.round((h * 0.45) / Math.max(...items.map((i) => i.size)));
  for (;;) {
    const laid: { t: string; color: string; px: number }[] = [];
    let total = 0, fits = true;
    for (const it of items) {
      const px = Math.max(5, Math.round(size * it.size));
      ctx.font = `bold ${px}px ${FONT}`;
      let cur = "";
      const segs: string[] = [];
      for (const word of it.text.trim().split(/\s+/)) {
        const t = cur ? cur + " " + word : word;
        if (cur && ctx.measureText(t).width > w - 2 * padX) { segs.push(cur); cur = word; } else cur = t;
      }
      if (cur) segs.push(cur);
      for (const t of segs) { if (ctx.measureText(t).width > w - 2 * padX) fits = false; laid.push({ t, color: it.color, px }); total += px * 1.2; }
    }
    if ((fits && total <= h - 2 * padY) || size <= 5) {
      ctx.textBaseline = "middle";
      ctx.textAlign = cfg.text_align;
      const tx = cfg.text_align === "left" ? x0 + padX : cfg.text_align === "right" ? x0 + w - padX : x0 + w / 2;
      let yy = y + (h - total) / 2;
      for (const l of laid) { ctx.font = `bold ${l.px}px ${FONT}`; ctx.fillStyle = l.color; ctx.fillText(l.t, tx, yy + (l.px * 1.2) / 2); yy += l.px * 1.2; }
      return;
    }
    size = Math.max(5, Math.floor(size * 0.93));
  }
}

/** Where the rows are on the preview canvas (1/4 scale of the real frame). Vertical: top clip / text row / bottom clip. Side: clip(s) left, text pane right. */
function geometry(cfg: StackConfig, side: boolean, hasB: boolean, paneLeft = false) {
  if (side) {
    const cw = SW, ch = SH, lw = Math.round((cw * cfg.left_pct) / 100), th = hasB ? Math.round((ch * cfg.split_pct) / 100) : ch;
    const cx = paneLeft ? cw - lw : 0;                      // the clip area starts here; the text pane takes the other side
    return { cw, ch, a: { x: cx, y: 0, w: lw, h: th }, b: hasB ? { x: cx, y: th, w: lw, h: ch - th } : null, t: { x: paneLeft ? 0 : lw, y: 0, w: cw - lw, h: ch } };
  }
  const cw = VW, ch = VH, th = Math.round((ch * cfg.top_pct) / 100), tx = Math.round((ch * cfg.text_pct) / 100);
  return { cw, ch, a: { x: 0, y: 0, w: cw, h: th }, t: { x: 0, y: th, w: cw, h: tx }, b: { x: 0, y: th + tx, w: cw, h: ch - th - tx } as Rect | null };
}

function Swatches({ value, colors, onPick }: { value: string; colors: string[]; onPick: (c: string) => void }) {
  return (
    <span className="swatches">
      {colors.map((c) => <button key={c} type="button" className={"swatch" + (c.toLowerCase() === value.toLowerCase() ? " on" : "")} style={{ background: c }} onClick={() => onPick(c)} title={c} />)}
      <input type="color" className="colorpick" value={value} onChange={(e) => onPick(e.target.value)} title="Pick any colour" />
    </span>
  );
}
function Sizes({ value, onPick }: { value: number; onPick: (v: number) => void }) {
  return <span className="sizes">{SIZES.map(([l, v]) => <button key={l} type="button" className={Math.abs(value - v) < 0.05 ? "on" : ""} onClick={() => onPick(v)}>{l}</button>)}</span>;
}

interface Props {
  layout: "vertical" | "side"; paneLeft: boolean; twoClips: boolean; setTwoClips: (v: boolean) => void;         // side layout: one clip + text pane, or two clips + text pane
  cfg: StackConfig; setCfg: (c: StackConfig) => void;
  b: ClipB | null; bref: VRef; ctl: BCtl;
  getA: () => HTMLVideoElement | null;
  a: { inF: number | null; outF: number | null; cur: number; frames: number; fps: number };
  seekA: (abs: number, play?: boolean) => void;
}

export default function StackedPanel({ layout, paneLeft, twoClips, setTwoClips, cfg, setCfg, b, bref, ctl, getA, a, seekA }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [previewing, setPreviewing] = useState(false);
  const overflow = useRef<{ top: Overflow; bottom: Overflow }>({ top: { ox: 0, oy: 0 }, bottom: { ox: 0, oy: 0 } });
  const side = layout === "side", hasB = !side || twoClips;
  const g = geometry(cfg, side, hasB, paneLeft);
  const live = useRef({ cfg, b, a, previewing, side, hasB, paneLeft });
  live.current = { cfg, b, a, previewing, side, hasB, paneLeft };
  const fpsB = ctl.fps;
  const patch = (p: Partial<StackConfig>) => setCfg({ ...cfg, ...p });

  // Preview sound follows the Sound choice (same rule as the export): A, B, or both mixed (B at its level, nothing louder than full volume).
  // Browsers cannot go above 100%, so for a level above 100% the top clip is turned down instead.
  const applySound = () => {
    const { cfg: c, hasB: hb } = live.current;
    if (!hb) return;
    const A = getA(), B = bref.current;
    const gain = Math.max(0, c.mix_b_gain), top = c.audio === "mix" ? Math.max(1, gain) : 1;
    const set = (v: HTMLVideoElement | null, muted: boolean, vol: number) => {
      if (!v) return;
      if (v.muted !== muted) v.muted = muted;
      if (Math.abs(v.volume - vol) > 0.001) v.volume = Math.min(1, Math.max(0, vol));
    };
    set(A, c.audio === "b", c.audio === "mix" ? 1 / top : 1);
    set(B, c.audio === "a", c.audio === "mix" ? gain / top : 1);
  };
  useEffect(() => { applySound(); }, [cfg.audio, cfg.mix_b_gain, hasB, b?.rid, b?.gen, b?.proxyReady]);    // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { const A = getA(); if (A) { A.muted = false; A.volume = 1; } }, []);      // leaving the stacked layouts: the normal player is untouched again

  // ---- preview: draw both videos into the three rows; stop each clip at its Out point (the picture then holds, like the export)
  useEffect(() => {
    let raf = 0;
    const loop = () => {
      const cv = canvasRef.current, ctx = cv?.getContext("2d");
      const { cfg: c, b: bb, a: aa, previewing: pv, side: sd, hasB: hb, paneLeft: pl } = live.current;
      if (cv && ctx) {
        const gg = geometry(c, sd, hb, pl);
        overflow.current.top = drawBand(ctx, getA(), gg.a, c.top_fit, c.top_x, c.top_y, c.top_inset, sd);
        drawText(ctx, c, gg.t);
        overflow.current.bottom = gg.b ? drawBand(ctx, bref.current, gg.b, c.bottom_fit, c.bottom_x, c.bottom_y, c.bottom_inset, sd) : { ox: 0, oy: 0 };
      }
      if (pv) {
        applySound();                                    // the top player is rebuilt when the preview crosses into the next recording
        const av = getA(), bv = hb ? bref.current : null;
        if (av && !av.paused && aa.outF !== null && aa.cur >= aa.outF) { av.pause(); seekA(aa.outF); }
        if (bv && bb && !bv.paused && bb.outF !== null && bb.chunkStart + Math.floor(bv.currentTime * fpsB + 1e-3) >= bb.outF) { bv.pause(); ctl.seek(bb.outF); }
        if ((!av || av.paused) && (!hb || !bv || bv.paused)) setPreviewing(false);
      }
      raf = requestAnimationFrame(loop);
    };
    loop();
    return () => cancelAnimationFrame(raf);
  }, [getA, seekA, ctl.seek, fpsB, bref]);   // eslint-disable-line react-hooks/exhaustive-deps

  const playBoth = () => {
    if (a.inF === null || (hasB && (!b || b.inF === null))) return;
    applySound();
    seekA(a.inF, true);
    getA()?.play().catch(() => {});
    if (hasB && b && b.inF !== null) { ctl.seek(b.inF, true); bref.current?.play().catch(() => {}); }
    setPreviewing(true);
  };
  const stopBoth = () => { getA()?.pause(); if (hasB) bref.current?.pause(); setPreviewing(false); };

  // ---- dragging: row borders, and the picture inside a "fill" row
  const dragDivider = (which: 1 | 2) => (e: React.PointerEvent) => {
    if (e.buttons !== 1 || !boxRef.current) return;
    const r = boxRef.current.getBoundingClientRect();
    const pct = clamp(((e.clientY - r.top) / r.height) * 100, 0, 100);
    const round = (x: number) => Math.round(x * 2) / 2;
    if (which === 1) patch({ top_pct: round(clamp(pct, MIN_TOP, Math.min(MAX_TOP, 100 - cfg.text_pct - MIN_BOTTOM))) });
    else patch({ text_pct: round(clamp(pct - cfg.top_pct, MIN_TEXT, Math.min(MAX_TEXT, 100 - cfg.top_pct - MIN_BOTTOM))) });
  };
  const dragSide = (which: "left" | "split") => (e: React.PointerEvent) => {       // side layout: the bar between clips and text pane / between the two clips
    if (e.buttons !== 1 || !boxRef.current) return;
    const r = boxRef.current.getBoundingClientRect(), round = (x: number) => Math.round(x * 2) / 2;
    const px = ((e.clientX - r.left) / r.width) * 100;
    if (which === "left") patch({ left_pct: round(clamp(paneLeft ? 100 - px : px, 30, 80)) });         // left_pct is always the width of the clip area
    else patch({ split_pct: round(clamp(((e.clientY - r.top) / r.height) * 100, 20, 80)) });
  };
  const pan = useRef<{ w: "top" | "bottom"; sx: number; sy: number; x0: number; y0: number } | null>(null);
  const panDown = (w: "top" | "bottom") => (e: React.PointerEvent) => {
    if ((w === "top" ? cfg.top_fit : cfg.bottom_fit) !== "fill") return;
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    pan.current = { w, sx: e.clientX, sy: e.clientY, x0: w === "top" ? cfg.top_x : cfg.bottom_x, y0: w === "top" ? cfg.top_y : cfg.bottom_y };
  };
  const panMove = (e: React.PointerEvent) => {
    const p = pan.current; if (!p || e.buttons !== 1) return;
    const ov = overflow.current[p.w];
    const nx = ov.ox > 1 ? clamp(p.x0 - (e.clientX - p.sx) / ov.ox, 0, 1) : p.x0;
    const ny = ov.oy > 1 ? clamp(p.y0 - (e.clientY - p.sy) / ov.oy, 0, 1) : p.y0;
    patch(p.w === "top" ? { top_x: nx, top_y: ny } : { bottom_x: nx, bottom_y: ny });
  };

  // ---- text lines: one line of the box = one line of the picture, each with its own colour and size
  const lines = cfg.text_lines;
  const setText = (value: string) => {
    const parts = value.split("\n").slice(0, 10);
    const last = lines[lines.length - 1] || { color: "#ffffff", size: 1 };
    patch({ text_lines: parts.map((t, i) => ({ text: t, color: lines[i]?.color ?? last.color, size: lines[i]?.size ?? last.size })), text: parts.join(" ").trim() });
  };
  const setLine = (i: number, p: Partial<{ color: string; size: number }>) => patch({ text_lines: lines.map((l, j) => (j === i ? { ...l, ...p } : l)) });
  const setAll = (p: Partial<{ color: string; size: number }>) => patch({ text_lines: lines.map((l) => ({ ...l, ...p })) });

  // ---- lengths and the sound warning
  const bN = bFrames(b);
  const bOut = bN ? Math.max(1, Math.round((bN * a.fps) / fpsB)) : 0;
  const total = hasB ? Math.max(a.frames, bOut) : a.frames;
  const soundShort = hasB && total > 0 && ((cfg.audio === "a" && a.frames < total) || (cfg.audio === "b" && bOut < total));
  const sec = (n: number) => `${(n / a.fps).toFixed(1)} s`;
  const maxText = Math.min(MAX_TEXT, 100 - cfg.top_pct - MIN_BOTTOM);

  return (
    <div className="stackpanel">
      <h4>{side ? "Layout (16:9 news)" : "Layout (9:16)"}</h4>
      {side && (
        <div className="lnrow"><span className="small muted">Clips</span>
          <button type="button" className={!twoClips ? "on" : ""} onClick={() => setTwoClips(false)}>One clip</button>
          <button type="button" className={twoClips ? "on" : ""} onClick={() => setTwoClips(true)}>Two clips (top and bottom)</button></div>)}
      <div className="stackprev" ref={boxRef} style={{ width: g.cw, height: g.ch }}>
        <canvas ref={canvasRef} width={g.cw} height={g.ch} />
        <div className="stkband" style={{ left: g.a.x, top: g.a.y, width: g.a.w, height: g.a.h, cursor: cfg.top_fit === "fill" ? "grab" : "default" }} onPointerDown={panDown("top")} onPointerMove={panMove} />
        {g.b && <div className="stkband" style={{ left: g.b.x, top: g.b.y, width: g.b.w, height: g.b.h, cursor: cfg.bottom_fit === "fill" ? "grab" : "default" }} onPointerDown={panDown("bottom")} onPointerMove={panMove} />}
        {!side && <>
          <div className="stkhandle" style={{ top: g.a.h }} title="Drag to resize the top clip" onPointerDown={(e) => (e.target as HTMLElement).setPointerCapture?.(e.pointerId)} onPointerMove={dragDivider(1)} />
          <div className="stkhandle" style={{ top: g.a.h + g.t.h }} title="Drag to resize the text row" onPointerDown={(e) => (e.target as HTMLElement).setPointerCapture?.(e.pointerId)} onPointerMove={dragDivider(2)} /></>}
        {side && <>
          <div className="stkhandle v" style={{ left: paneLeft ? g.t.w : g.t.x }} title="Drag to resize the text pane" onPointerDown={(e) => (e.target as HTMLElement).setPointerCapture?.(e.pointerId)} onPointerMove={dragSide("left")} />
          {hasB && <div className="stkhandle" style={{ top: g.a.h, left: g.a.x, width: g.a.w }} title="Drag to resize the two clips" onPointerDown={(e) => (e.target as HTMLElement).setPointerCapture?.(e.pointerId)} onPointerMove={dragSide("split")} />}</>}
      </div>
      <div className="muted small">{side
        ? `Drag the white bars to resize. In Fill mode, drag the picture to position it. Clips ${cfg.left_pct}% wide · text pane ${Math.round((100 - cfg.left_pct) * 10) / 10}%${hasB ? ` · top clip ${cfg.split_pct}% tall` : ""}`
        : `Drag the two white bars to resize the rows. In Fill mode, drag the picture to position it. Top ${cfg.top_pct}% · text ${cfg.text_pct}% · bottom ${Math.round((100 - cfg.top_pct - cfg.text_pct) * 10) / 10}%`}</div>
      <div className="formgrid2">
        <label>{hasB ? "Top clip (A)" : "Clip (A)"}<select value={cfg.top_fit} onChange={(e) => patch({ top_fit: e.target.value as any })}><option value="fit">Fit: whole picture</option><option value="fill">Fill: crop to the row</option></select></label>
        {hasB ? <label>Bottom clip (B)<select value={cfg.bottom_fit} onChange={(e) => patch({ bottom_fit: e.target.value as any })}><option value="fit">Fit: whole picture</option><option value="fill">Fill: crop to the row</option></select></label> : <span />}
      </div>
      {!side && (cfg.top_fit === "fit" || (hasB && cfg.bottom_fit === "fit")) && (
        <div className="formgrid2">
          {cfg.top_fit === "fit" ? <label>{hasB ? "Top blur margin" : "Blur margin"} {cfg.top_inset}%<input type="range" min={0} max={20} step={1} value={cfg.top_inset} onChange={(e) => patch({ top_inset: +e.target.value })} /></label> : <span />}
          {hasB && cfg.bottom_fit === "fit" ? <label>Bottom blur margin {cfg.bottom_inset}%<input type="range" min={0} max={20} step={1} value={cfg.bottom_inset} onChange={(e) => patch({ bottom_inset: +e.target.value })} /></label> : <span />}
        </div>)}

      <h4>{side ? "Text pane" : "Text row"}</h4>
      <textarea rows={3} maxLength={400} value={lines.map((l) => l.text).join("\n")} onChange={(e) => setText(e.target.value)}
        placeholder={"Type or paste the newsroom text.\nEach line of this box is one line on the picture."} style={{ minHeight: 70 }} />
      {!side && <label>Row height {cfg.text_pct}%<input type="range" min={MIN_TEXT} max={maxText} step={0.5} value={Math.min(cfg.text_pct, maxText)} onChange={(e) => patch({ text_pct: +e.target.value })} /></label>}
      <div className="lnrow head"><b>All lines</b><Swatches value={lines[0]?.color || "#ffffff"} colors={TEXT_COLORS} onPick={(c) => setAll({ color: c })} /><Sizes value={lines[0]?.size ?? 1} onPick={(v) => setAll({ size: v })} /></div>
      {lines.map((l, i) => (
        <div className="lnrow" key={i}>
          <div className="lntext" title={l.text}>{i + 1}. {l.text || "(empty line)"}</div>
          <Swatches value={l.color} colors={TEXT_COLORS} onPick={(c) => setLine(i, { color: c })} />
          <Sizes value={l.size} onPick={(v) => setLine(i, { size: v })} />
        </div>))}
      <div className="lnrow"><span className="small muted">Align</span>
        {(["left", "center", "right"] as const).map((al) => <button key={al} type="button" className={cfg.text_align === al ? "on" : ""} onClick={() => patch({ text_align: al })}>{al}</button>)}</div>
      <div className="lnrow"><span className="small muted">{side ? "Pane colour" : "Row colour"}</span><Swatches value={cfg.bg_color} colors={BG_COLORS} onPick={(c) => patch({ bg_color: c })} /></div>
      <div className="lnrow"><label className="small" style={{ margin: 0 }}><input type="checkbox" style={{ display: "inline", width: "auto" }} checked={cfg.bg_color2 !== null} onChange={(e) => patch({ bg_color2: e.target.checked ? "#2a0a7a" : null })} /> Gradient to</label>
        {cfg.bg_color2 !== null && <Swatches value={cfg.bg_color2} colors={BG_COLORS} onPick={(c) => patch({ bg_color2: c })} />}</div>

      {hasB ? (<>
        <h4>Sound</h4>
        <div className="checklist">
          {([["a", "Top clip (A)"], ["b", "Bottom clip (B)"], ["mix", "Both mixed"]] as const).map(([v, l]) => (
            <label key={v}><input type="radio" name="stkaudio" checked={cfg.audio === v} onChange={() => patch({ audio: v })} /> {l}</label>))}
        </div>
        {cfg.audio === "mix" && <label className="small">Bottom clip level {Math.round(cfg.mix_b_gain * 100)}%<input type="range" min={0} max={150} value={Math.round(cfg.mix_b_gain * 100)} onChange={(e) => patch({ mix_b_gain: +e.target.value / 100 })} /></label>}
        {soundShort && <div className="warnbox">The clip you chose for the sound is the shorter one: the sound goes silent while the other clip keeps playing.</div>}
      </>) : <div className="muted small">Sound comes from the clip.</div>}

      <div className="summary">
        <div>{hasB ? "Top clip A" : "Clip"}: <b>{a.frames ? sec(a.frames) : "mark In and Out"}</b></div>
        {hasB && <div>Bottom clip B: <b>{bN ? sec(bOut) : "pick a clip, mark In and Out"}</b></div>}
        {hasB && <div>Video length: <b>{total && bN ? sec(total) : "—"}</b> <span className="muted small">(the longer clip sets it; the shorter one holds its last frame)</span></div>}
      </div>
      <div className="btnrow">
        <button disabled={a.inF === null || (hasB && (!b || b.inF === null))} onClick={previewing ? stopBoth : playBoth}>{previewing ? "❚❚ Stop preview" : hasB ? "▶ Preview both from In" : "▶ Preview from In"}</button>
      </div>
    </div>
  );
}
