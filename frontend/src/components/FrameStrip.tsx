import { useEffect, useRef, useState } from "react";
import { api } from "../api";

interface StripState { status: "building" | "ready" | "failed"; interval_s?: number; count?: number; done?: number; have?: number[]; reason?: string }

/**
 * A row of small pictures across the WHOLE recording, so an editor can see what is where and click the scene they want, before any
 * video preview exists. Hover shows the picture and the timecode under the pointer. Pictures are for finding a scene only (nearest key
 * frame); the exact frame is chosen afterwards in the player.
 */
export default function FrameStrip({ rid, gen, startFrame, nFrames, fps, cur, tc, onPick }: {
  rid: number; gen: number; startFrame: number; nFrames: number; fps: number; cur: number; tc: (abs: number) => string; onPick: (abs: number) => void;
}) {
  const [st, setSt] = useState<StripState | null>(null);
  const [wave, setWave] = useState<number[] | null>(null);      // loudness per second, 0..255 (null = not known yet or no audio)
  const cv = useRef<HTMLCanvasElement>(null);
  const [skim, setSkim] = useState<{ ready: boolean; duration: number }>({ ready: false, duration: 0 });     // tiny video for smooth scrubbing
  const [skimFrame, setSkimFrame] = useState(false);                // the scrub video has shown a picture for the current hover
  const sv = useRef<HTMLVideoElement>(null);
  const [w, setW] = useState(0);
  const [hover, setHover] = useState<number | null>(null);      // 0..1 along the strip
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true, timer: number | undefined;
    setSt(null);
    const poll = async () => {
      try {
        const s = await api<StripState>("GET", `/api/recordings/${rid}/strip`);
        if (!alive) return;
        setSt(s);
        if (s.status === "building") timer = window.setTimeout(poll, 1000);
      } catch { if (alive) setSt({ status: "failed" }); }
    };
    poll();
    return () => { alive = false; if (timer) window.clearTimeout(timer); };
  }, [rid, gen]);

  useEffect(() => {
    let alive = true, timer: number | undefined;
    setWave(null);
    const poll = async () => {
      try {
        const r = await api<{ status: string; values?: number[] }>("GET", `/api/recordings/${rid}/waveform`);
        if (!alive) return;
        if (r.status === "building") timer = window.setTimeout(poll, 3000);
        else if (r.status === "ready" && r.values?.length) setWave(r.values);
      } catch { /* the strip works without it */ }
    };
    poll();
    return () => { alive = false; if (timer) window.clearTimeout(timer); };
  }, [rid, gen]);

  useEffect(() => {
    let alive = true, timer: number | undefined;
    setSkim({ ready: false, duration: 0 });
    const poll = async () => {
      try {
        const r = await api<{ status: string; duration_s?: number }>("GET", `/api/recordings/${rid}/skim`);
        if (!alive) return;
        if (r.status === "building") timer = window.setTimeout(poll, 3000);
        else if (r.status === "ready") setSkim({ ready: true, duration: r.duration_s || 0 });
      } catch { /* the pictures still work */ }
    };
    poll();
    return () => { alive = false; if (timer) window.clearTimeout(timer); };
  }, [rid, gen]);

  // scrub video: follow the pointer (one seek at a time, the latest position wins)
  useEffect(() => {
    const v = sv.current;
    if (!v || !skim.ready || hover === null) { setSkimFrame(false); return; }
    const t = Math.min(Math.max(0, hover * (skim.duration || totalS)), Math.max(0, (v.duration || Infinity) - 0.05));
    if (!v.seeking) v.currentTime = t; else { const once = () => { v.currentTime = t; }; v.addEventListener("seeked", once, { once: true }); }
  }, [hover, skim.ready]);   // eslint-disable-line react-hooks/exhaustive-deps

  // draw the loudness: one column of pixels per slice of the recording, tallest level in the slice
  useEffect(() => {
    const c = cv.current; if (!c || !wave || !w) return;
    const dpr = window.devicePixelRatio || 1, H = 30;
    c.width = Math.round(w * dpr); c.height = H * dpr;
    const g = c.getContext("2d"); if (!g) return;
    g.clearRect(0, 0, c.width, c.height);
    g.fillStyle = getComputedStyle(c).color || "#2563eb";
    const cols = Math.max(1, Math.floor(c.width / dpr / 2));        // 2 px wide columns
    for (let x = 0; x < cols; x++) {
      const a = Math.floor((x / cols) * wave.length), b = Math.max(a + 1, Math.floor(((x + 1) / cols) * wave.length));
      let m = 0; for (let i = a; i < b && i < wave.length; i++) if (wave[i] > m) m = wave[i];
      const h = Math.max(1, Math.round((m / 255) * H * dpr));
      g.fillRect(x * 2 * dpr, (c.height - h) / 2 > 0 ? (c.height - h) / 2 : 0, 1.5 * dpr, h);
    }
  }, [wave, w]);

  useEffect(() => {
    const el = box.current; if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el); setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const tileUrl = (i: number) => `/api/recordings/${rid}/strip/${i}?g=${gen}`;
  const count = st?.count || 0, interval = st?.interval_s || 1, totalS = nFrames / fps;
  const have = new Set(st?.have ?? []);
  const nearest = (i: number): number | null => {   // the closest picture that exists now: every cell shows something as soon as the first pictures are made
    for (let d = 0; d < count; d++) { if (have.has(i - d)) return i - d; if (have.has(i + d)) return i + d; }
    return null;
  };
  // show only as many pictures as fit at a readable size (about 84 px wide each)
  const step = count && w ? Math.max(1, Math.ceil((84 * count) / w)) : 1;
  const shown: number[] = []; for (let i = 0; i < count; i += step) shown.push(i);
  const frac = (e: React.PointerEvent) => { const r = box.current!.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width); };
  const hoverIdx = hover === null ? null : nearest(Math.min(count - 1, Math.floor((hover * totalS) / interval)));
  const absAt = (f: number) => startFrame + Math.min(nFrames - 1, Math.round(f * nFrames));

  if (st?.status === "failed") return <div className="muted small">The picture strip could not be made{st.reason ? ` (${st.reason})` : ""}. The timeline still works.</div>;
  return (
    <div className="framestrip-wrap" data-tour="strip">
      <div className="framestrip" ref={box} role="group" aria-label="Pictures across the whole recording. Click one to go to that time."
        onPointerMove={(e) => setHover(frac(e))} onPointerLeave={() => setHover(null)} onClick={(e) => onPick(absAt(frac(e as unknown as React.PointerEvent)))}>
        {!st || (!have.size && st.status === "building") ? <div className="muted small framestrip-msg">Making pictures…</div> : shown.map((i) => (
          <div key={i} className="fs-cell" style={{ width: `${(Math.min(step, count - i) / count) * 100}%` }}>
            {(() => { const t = nearest(i); return t !== null && <img key={t} src={tileUrl(t)} alt="" draggable={false} onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />; })()}
          </div>
        ))}
        <div className="fs-head" style={{ left: `${clamp((cur - startFrame) / nFrames) * 100}%` }} />
        {count > 0 && (
          <div className="fs-pop" style={{ left: `${clamp(hover ?? 0, 0.08, 0.92) * 100}%`, visibility: hover === null ? "hidden" : "visible" }}>
            {skim.ready && <video ref={sv} src={`/api/recordings/${rid}/skim/video?g=${gen}`} muted playsInline preload="auto" onSeeked={() => setSkimFrame(true)}
              style={{ display: skimFrame ? "block" : "none" }} />}
            {hover !== null && hoverIdx !== null && !(skim.ready && skimFrame) && <img src={tileUrl(hoverIdx)} alt="" draggable={false} />}
            <div className="mono small">{tc(absAt(hover ?? 0))}</div>
          </div>
        )}
      </div>
      {wave && (
        <div className="fs-wave" onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); setHover(clamp((e.clientX - r.left) / r.width)); }} onPointerLeave={() => setHover(null)}
          onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); onPick(absAt(clamp((e.clientX - r.left) / r.width))); }}
          title="Loudness: tall = speech or music, flat = silence">
          <canvas ref={cv} style={{ width: "100%", height: 30, display: "block" }} />
          <div className="fs-head fs-head-wave" style={{ left: `${clamp((cur - startFrame) / nFrames) * 100}%` }} />
        </div>
      )}
      {st?.status === "building" && count > 0 && <div className="muted small">Making pictures… {st.done ?? 0} of {count}. You can already click the ones you see.</div>}
    </div>
  );
}

const clamp = (x: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, x));
