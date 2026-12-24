import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { OkToast } from "../components/Feedback";
import { PageSkel } from "../components/States";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, BrandingTemplate, Chunk, Piece, ExportRow, Recording, StackConfig, Timeline } from "../api";
import LayoutPicker, { Preset } from "../components/LayoutPicker";
import StackedPanel, { bFrames, ClipB, ClipBPlayer, DEFAULT_STACK, useClipB } from "../components/StackedPanel";
import { fmtDuration, framesToTc, fpsValue, tcToAbsolute } from "../timecode";
import { clearDraft, draftKey } from "../drafts";
import ChunkDialog from "../components/ChunkDialog";
import FrameStrip from "../components/FrameStrip";
import AssetLibrary from "../components/AssetLibrary";
import ChangeClipA from "../components/ChangeClipA";
import MpvOpen from "../components/MpvOpen";
import MpvStaged from "../components/MpvStaged";

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));

type Win = { id: number; start: number; n: number };
/** Parts of a recording that have been prepared one at a time (only used while the whole recording is not ready). */
const winsOf = (c?: Chunk): Win[] => (c && !c.full_ready ? c.windows || [] : []);
const nearestWin = (ws: Win[], local: number): Win => ws.reduce((best, w) => {
  const d = (x: Win) => (local < x.start ? x.start - local : local >= x.start + x.n ? local - (x.start + x.n - 1) : 0);
  return d(w) < d(best) ? w : best;
}, ws[0]);
const PIECES_KEY = "aircast.pieces";   // the piece list survives moving between recordings (kept in this browser tab only)
const loadPieces = (): Piece[] => { try { return JSON.parse(sessionStorage.getItem(PIECES_KEY) || "[]"); } catch { return []; } };

// The working state of one recording (marks, layout, text, bottom clip ...) is kept in this browser tab, so going to another screen
// (Exports, Admin ...) and coming back finds everything as it was. Closing the tab forgets it, like the piece list.
interface Draft {
  inF: number | null; outF: number | null; preset: Preset; twoClips: boolean; stack: StackConfig; clipB: ClipB | null; name: string; cropPos: number;
  tplId: number | ""; ltText: string; title: string; cur: number | null; filename?: string; savedAt?: number;
}
const loadDraft = (id: string | undefined): Partial<Draft> => {
  try { const j = JSON.parse(sessionStorage.getItem(draftKey(id)) || "null"); return j && typeof j === "object" ? j : {}; } catch { return {}; }
};

export default function Editor() {
  const { id } = useParams();
  const [d0] = useState<Partial<Draft>>(() => loadDraft(id));          // read once, when the screen opens
  const nav = useNavigate();
  const [rec, setRec] = useState<Recording | null>(null);
  const [tl, setTl] = useState<Timeline | null>(null);
  const [err, setErr] = useState("");
  const [cur, setCur] = useState(0);
  const [inF, setIn] = useState<number | null>(d0.inF ?? null);
  const [outF, setOut] = useState<number | null>(d0.outF ?? null); // last INCLUDED frame
  const [playing, setPlaying] = useState(false);
  const [winMsg, setWinMsg] = useState("");                               // chunk preview: notes such as "outside the loaded chunk"
  const [chunkIdx, setChunkIdx] = useState(0);
  const [preset, setPreset] = useState<Preset>(d0.preset ?? "landscape");
  const [twoClips, setTwoClips] = useState(d0.twoClips ?? true);                  // side layout: one clip + text pane, or two clips + text pane
  const [stack, setStack] = useState<StackConfig>({ ...DEFAULT_STACK, ...(d0.stack || {}) });
  const [clipB, setClipB] = useState<ClipB | null>(d0.clipB ? { ...d0.clipB, proxyReady: false } : null);   // preview readiness is re-checked below
  const bref = useRef<HTMLVideoElement>(null);
  const bctl = useClipB(clipB, bref);
  const [name, setName] = useState(d0.name ?? "");
  const [cropPos, setCropPos] = useState(d0.cropPos ?? 0.5);
  const [guides, setGuides] = useState(true);
  const [templates, setTemplates] = useState<BrandingTemplate[]>([]);
  const [tplId, setTplId] = useState<number | "">(d0.tplId ?? "");
  const [ltText, setLtText] = useState(d0.ltText ?? "");
  const [title, setTitle] = useState(d0.title ?? "");
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [busy, setBusy] = useState(false);
  const [pieces, setPieces] = useState<Piece[]>(loadPieces);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [restored, setRestored] = useState(() => d0.inF != null || d0.outF != null || !!(d0.clipB && (d0.clipB.inF != null || d0.clipB.outF != null)));     // work from an earlier visit was brought back
  const startFresh = () => {
    clearDraft(id);
    setIn(null); setOut(null); setPreset("landscape"); setTwoClips(true); setStack(DEFAULT_STACK); setClipB(null); setName(""); setTitle(""); setLtText(""); setCropPos(0.5);
    const def = templates.find((t) => t.is_default); setTplId(def ? def.id : "");
    setRestored(false); setMsg(null);
  };
  const [tcIn, setTcIn] = useState(""), [tcOut, setTcOut] = useState(""), [tcGo, setTcGo] = useState("");

  const vref = useRef<HTMLVideoElement>(null);
  const pending = useRef<{ local: number; play: boolean } | null>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const tlRef = useRef<Timeline | null>(null);
  tlRef.current = tl;
  const curRef = useRef(0);
  curRef.current = cur;
  const chunkIdxRef = useRef(0);
  chunkIdxRef.current = chunkIdx;

  const fps = useMemo(() => (tl ? { num: tl.fps_num, den: tl.fps_den } : { num: 25, den: 1 }), [tl]);
  const fv = fpsValue(fps);
  const drop = !!tl?.tc_drop;
  const tc = useCallback((n: number) => framesToTc(n, fps, drop), [fps, drop]);

  useEffect(() => {
    api<{ items: BrandingTemplate[] }>("GET", "/api/branding/templates").then((d) => {
      setTemplates(d.items);
      const def = d.items.find((t) => t.is_default);
      if (def && d0.tplId === undefined) setTplId(def.id);       // pre-selected only when an admin marked it default (and nothing was saved here); "No branding" is always selectable
      if (typeof d0.tplId === "number" && !d.items.some((t) => t.id === d0.tplId)) setTplId("");     // the saved template no longer exists
    }).catch(() => {});
  }, []);

  // ---- load recording + timeline; poll while proxies are being prepared
  useEffect(() => {
    let alive = true, first = true;
    const load = async () => {
      try {
        const [r, t] = await Promise.all([api<Recording>("GET", `/api/recordings/${id}`), api<Timeline>("GET", `/api/recordings/${id}/timeline`)]);
        if (!alive) return;
        setRec(r); setTl(t); setErr("");
        if (first) {
          first = false;
          const wantCur = d0.cur;
          const at = typeof wantCur === "number" ? t.chunks.find((c) => wantCur >= c.start && wantCur < c.end) : undefined;      // where the playhead was
          const anchor = at || t.chunks.find((c) => c.recording_id === Number(id)) || t.chunks[0];
          let startAt = at ? (wantCur as number) : anchor.start;
          const qt = new URLSearchParams(window.location.search).get("t");
          if (qt !== null && qt !== "" && isFinite(Number(qt)) && Number(qt) >= 0) {          // opened from Quick clip: show that time
            focusRef.current = anchor.start + Math.round(Number(qt) * (t.fps_num / t.fps_den));
            startAt = focusRef.current;
          }
          setCur(startAt); curRef.current = startAt; playheadKnown.current = true;
          setChunkIdx(t.chunks.indexOf(anchor));
          pending.current = { local: startAt - anchor.start, play: false };
          if (d0.inF != null && (d0.inF < t.start || d0.inF >= t.end)) setIn(null);
          if (d0.outF != null && (d0.outF < t.start || d0.outF >= t.end)) setOut(null);
          // Opening a recording starts its preview right away (the one being opened first), so nobody has to click "Prepare".
          const todo = t.chunks.filter((c) => c.proxy_status === "none" || c.proxy_status === "failed")
            .sort((a, b) => Number(b === anchor) - Number(a === anchor));
          for (const c of todo) { try { await api("POST", `/api/recordings/${c.recording_id}/proxy`); } catch { /* viewers may not start previews */ } }
          if (todo.length) { try { setTl(await api<Timeline>("GET", `/api/recordings/${id}/timeline`)); } catch { /* next poll will do it */ } }
        }
      } catch (e: any) { if (alive) setErr(e.message); }
    };
    load();
    const iv = setInterval(() => { if (!tlRef.current || tlRef.current.chunks.some((c) => c.proxy_status !== "ready" || c.windows_building || c.full_building)) load(); }, 4000);
    return () => { alive = false; clearInterval(iv); };
  }, [id]);

  const chunk = tl?.chunks[chunkIdx];
  const [winId, setWinId] = useState<number | null>(null), [showAdd, setShowAdd] = useState(false);
  const wsNow = winsOf(chunk);
  const activeWin: Win | null = wsNow.length ? wsNow.find((w) => w.id === winId) || nearestWin(wsNow, curRef.current - (chunk?.start || 0)) : null;
  const [zoomLoaded, setZoomLoaded] = useState(true);                  // timeline shows only the loaded part (big and easy to mark) or the whole recording
  const boxRef = useRef<HTMLDivElement>(null);
  const viewWin = tl && chunk && zoomLoaded && activeWin ? { a: chunk.start + activeWin.start, n: activeWin.n } : null;
  const activeWinRef = useRef<Win | null>(null); activeWinRef.current = activeWin;
  const pickRef = useRef<((abs: number) => void) | null>(null);      // asks for a preview part around a time that is not loaded yet
  const lastAsk = useRef({ t: 0, local: -1e9 });
  const wasPlaying = useRef(false);                                  // was the video playing when its source was swapped (part -> full recording)?
  const focusRef = useRef<number | null>(null);                       // a time just asked for with Quick clip: go there when its part is ready
  const winSig = chunk ? `${chunk.full_ready ? "F" : ""}${(chunk.windows || []).map((w) => `${w.id}:${w.start}:${w.n}`).join(",")}` : "";

  // ---- "preview is ready" alert: tab title while it is being built; a chime, a banner and (if allowed) a desktop notification when it is done
  const wasPreparing = useRef(false);
  const [readyNote, setReadyNote] = useState(false), [notifyOn, setNotifyOn] = useState(false);
  const canNotify = typeof window !== "undefined" && "Notification" in window && window.isSecureContext && Notification.permission !== "denied";
  const askNotify = async () => { try { setNotifyOn((await Notification.requestPermission()) === "granted"); } catch { /* not supported */ } };
  useEffect(() => {
    if (!chunk) return;
    if (chunk.proxy_status !== "ready") { wasPreparing.current = true; document.title = "⏳ Preparing preview · AirCast"; return; }
    document.title = "AirCast · Video Publishing";
    if (!wasPreparing.current) return;
    wasPreparing.current = false;
    setReadyNote(true);
    const t = window.setTimeout(() => setReadyNote(false), 10000);
    try {   // two soft notes
      const ac = new AudioContext(), g = ac.createGain(); g.gain.value = 0.08; g.connect(ac.destination);
      [660, 880].forEach((f, i) => { const o = ac.createOscillator(); o.frequency.value = f; o.connect(g); o.start(ac.currentTime + i * 0.16); o.stop(ac.currentTime + i * 0.16 + 0.14); });
      window.setTimeout(() => ac.close(), 800);
    } catch { /* sound blocked by the browser: the banner still shows */ }
    if (notifyOn && document.hidden && canNotify && Notification.permission === "granted") {
      try { new Notification("Preview is ready", { body: chunk.filename, icon: "/clipcast-mark.png" }); } catch { /* ignore */ }
    }
    return () => window.clearTimeout(t);
  }, [chunk?.recording_id, chunk?.proxy_status]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { document.title = "AirCast · Video Publishing"; }, []);

  const [hint, setHint] = useState(""), [moments, setMoments] = useState<{ rid: number; second: number; above_typical_db: number }[]>([]);
  const autoCrop = async () => {
    if (!chunk) return;
    setHint("Looking for faces…");
    try {
      const r = await api<{ crop_pos: number | null }>("GET", `/api/assist/${chunk.recording_id}/reframe?preset=${preset}&start_s=${vref.current?.currentTime || 0}`);
      if (r.crop_pos === null) setHint("No face found. Position the crop by hand.");
      else { setCropPos(r.crop_pos); setHint("Crop set. It stays fixed for the whole clip, so check it."); }
    } catch (e: any) { setHint(e.message); }
  };
  const suggest = async () => {
    if (!chunk) return;
    const rid = chunk.recording_id;
    setHint("Listening…");
    try {
      const r = await api<{ items: { second: number; above_typical_db: number }[] }>("GET", `/api/assist/${rid}/moments`);
      setMoments(r.items.map((m) => ({ ...m, rid })));
      setHint(r.items.length ? "" : "No loud moments stand out.");
    } catch (e: any) { setHint(e.message); }
  };
  const seekAbs = useCallback((abs: number, keepPlaying = false) => {
    const t = tlRef.current; if (!t) return;
    abs = clamp(Math.round(abs), t.start, t.end - 1);
    const idx = t.chunks.findIndex((c) => abs >= c.start && abs < c.end);
    if (idx < 0) return;
    const ch = t.chunks[idx];
    const ws = winsOf(ch);
    let local = abs - ch.start, w: Win | null = null;
    if (ws.length) {                              // only parts of this recording are loaded: stay inside the nearest one
      w = nearestWin(ws, local);
      if (local < w.start || local > w.start + w.n - 1) { const want = abs; local = clamp(local, w.start, w.start + w.n - 1); abs = ch.start + local; setWinMsg("Preparing a preview there. It starts as soon as it is ready."); pickRef.current?.(want); }
      else setWinMsg("");
    }
    setCur(abs);
    if (idx !== chunkIdxRef.current || (w && w.id !== activeWinRef.current?.id)) {
      pending.current = { local, play: keepPlaying };
      if (w) setWinId(w.id);
      if (idx !== chunkIdxRef.current) setChunkIdx(idx);
    } else { const v = vref.current; if (v) { if (!keepPlaying) v.pause(); v.currentTime = Math.max(0, (local - (w?.start || 0) + 0.5) / (t.fps_num / t.fps_den)); } }
  }, []);

  const onLoadedMeta = () => {
    const p = pending.current; const v = vref.current; const t = tlRef.current;
    if (p && v && t) { const ps = activeWinRef.current?.start || 0; v.currentTime = Math.max(0, (p.local - ps + 0.5) / (t.fps_num / t.fps_den)); pending.current = null; if (p.play) v.play().catch(() => {}); }
  };
  const onEnded = () => {
    const t = tlRef.current; if (!t) return;
    if (activeWinRef.current) { setPlaying(false); setWinMsg("End of this loaded part. Click the timeline to go to another part."); return; }
    const next = t.chunks[chunkIdxRef.current + 1];
    if (next) seekAbs(next.start, true); else setPlaying(false);
  };

  // loaded parts changed: go to the part just asked for, or into a loaded part if the playhead is outside all of them
  useEffect(() => {
    if (!chunk) return;
    const ws = winsOf(chunk); if (!ws.length) return;
    const target = focusRef.current ?? curRef.current;
    const inside = ws.some((w) => target - chunk.start >= w.start && target - chunk.start < w.start + w.n);
    if (focusRef.current != null) { if (inside) { const f = focusRef.current; focusRef.current = null; seekAbs(f); } return; }
    if (!inside) seekAbs(chunk.start + ws[0].start + Math.min(Math.round(30 * fv), Math.floor(ws[0].n / 2)));
  }, [chunk?.recording_id, winSig]);   // eslint-disable-line react-hooks/exhaustive-deps

  // the file behind the video changed (a part was merged, or the whole recording became ready): stay on the same frame
  const lastSrc = useRef("");
  useEffect(() => {
    const key = chunk ? `${chunk.recording_id}-${activeWin?.id ?? "F"}` : "";
    if (lastSrc.current && key !== lastSrc.current && !pending.current && chunk) pending.current = { local: curRef.current - chunk.start, play: wasPlaying.current };
    lastSrc.current = key;
  }, [chunk?.recording_id, activeWin?.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  // remember whether the video is playing, so a swap to the full recording carries on playing (a removed element also says "pause": ignored)
  useEffect(() => {
    const v = vref.current; if (!v) return;
    const on = () => { wasPlaying.current = true; }, off = () => { if (v.isConnected) wasPlaying.current = false; };
    v.addEventListener("play", on); v.addEventListener("pause", off); v.addEventListener("ended", off);
    return () => { v.removeEventListener("play", on); v.removeEventListener("pause", off); v.removeEventListener("ended", off); };
  }, [chunk?.recording_id, activeWin?.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  // opening a recording whose preview is not ready: make a one-minute preview part at the playhead at once (the full preview keeps building behind it)
  const autoWin = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!chunk) return;
    const st = chunk.proxy_status;
    if (st === "ready" || st === "failed" || chunk.full_ready || winsOf(chunk).length || chunk.windows_building) return;
    const key = `${chunk.recording_id}-${chunk.generation}`;
    if (autoWin.current.has(key)) return;
    autoWin.current.add(key);
    const local = focusRef.current != null ? focusRef.current - chunk.start : Math.max(0, curRef.current - chunk.start);
    const a = Math.max(0, local - Math.round(20 * fv)), b = Math.min(chunk.n_frames, a + Math.round(60 * fv));
    (async () => {
      try { await api("POST", `/api/recordings/${chunk.recording_id}/proxy-window`, { start_frame: a, end_frame: b }); setTl(await api<Timeline>("GET", `/api/recordings/${id}/timeline`)); }
      catch { /* an approver cannot ask for one: the page works as before */ }
    })();
  }, [chunk?.recording_id, chunk?.generation, chunk?.proxy_status]);   // eslint-disable-line react-hooks/exhaustive-deps

  // exact frame readout while playing/seeking
  useEffect(() => {
    const v = vref.current; if (!v || !chunk) return;
    let stop = false; let handle = 0;
    const apply = (mediaTime: number) => {
      const local = Math.floor(mediaTime * fv + 1e-3) + (activeWinRef.current?.start || 0);
      const abs = chunk.start + clamp(local, 0, chunk.n_frames - 1);
      if (abs !== curRef.current && !pending.current) setCur(abs);
    };
    const anyV = v as any;
    if (typeof anyV.requestVideoFrameCallback === "function") {
      const cb = (_n: number, meta: { mediaTime: number }) => { if (stop) return; apply(meta.mediaTime); handle = anyV.requestVideoFrameCallback(cb); };
      handle = anyV.requestVideoFrameCallback(cb);
      return () => { stop = true; anyV.cancelVideoFrameCallback?.(handle); };
    }
    const tu = () => apply(v.currentTime);
    v.addEventListener("timeupdate", tu); v.addEventListener("seeked", tu);
    return () => { v.removeEventListener("timeupdate", tu); v.removeEventListener("seeked", tu); };
  }, [chunk, fv, activeWin?.id]);

  const sideLayout = preset === "side" || preset === "sideleft";
  const stackish = preset === "stacked" || sideLayout;          // layouts built in the stacked panel
  const useB = preset === "stacked" || (sideLayout && twoClips);   // does this layout use a second clip?
  const cropMode = preset === "vertical" || preset === "square";     // movable-crop formats (stacked has its own layout panel)
  const ratio = preset === "square" ? 1 : 9 / 16;
  const cropFrac = tl ? Math.min(1, ratio / (tl.display_aspect || 16 / 9)) : ratio * 9 / 16;
  const drawCrop = useCallback(() => {
    const v = vref.current, cv = canvasRef.current;
    if (!v || !cv || !v.videoWidth) return;
    const ctx = cv.getContext("2d"); if (!ctx) return;
    const sw = Math.min(v.videoWidth, v.videoHeight * (preset === "square" ? 1 : 9 / 16)), sx = cropPos * (v.videoWidth - sw);
    ctx.drawImage(v, sx, 0, sw, v.videoHeight, 0, 0, cv.width, cv.height);
  }, [cropPos, preset]);
  useEffect(() => { if (cropMode) drawCrop(); }, [cropPos, cur, cropMode, drawCrop]);

  const dragCrop = (e: React.PointerEvent) => {
    const box = (e.currentTarget as HTMLElement).parentElement!.getBoundingClientRect();
    const left = (e.clientX - box.left) / box.width - cropFrac / 2;
    setCropPos(clamp(left / (1 - cropFrac), 0, 1));
  };

  const togglePlay = () => { const v = vref.current; if (!v) return; if (v.paused) v.play().catch(() => {}); else v.pause(); };

  // ---- keyboard
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) return;
      const step = e.shiftKey ? Math.round(fv) : 1;
      switch (e.key) {
        case " ": e.preventDefault(); togglePlay(); break;
        case "ArrowLeft": e.preventDefault(); seekAbs(curRef.current - step); break;
        case "ArrowRight": e.preventDefault(); seekAbs(curRef.current + step); break;
        case "i": case "I": setIn(curRef.current); break;
        case "o": case "O": setOut(curRef.current); break;
        case "q": case "Q": setIn((v) => { if (v !== null) seekAbs(v); return v; }); break;
        case "w": case "W": setOut((v) => { if (v !== null) seekAbs(v); return v; }); break;
        default: return;
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [fv, seekAbs]);

  useEffect(() => { setTcIn(inF !== null ? tc(inF) : ""); }, [inF, tc]);
  useEffect(() => { setTcOut(outF !== null ? tc(outF) : ""); }, [outF, tc]);
  const draftNow = { inF, outF, preset, twoClips, stack, clipB, name, cropPos, tplId, ltText, title };
  const draftRef = useRef(draftNow); draftRef.current = draftNow;
  const recNameRef = useRef(""); recNameRef.current = rec?.filename || "";
  const playheadKnown = useRef(false);          // false until the timeline has loaded: until then keep the saved playhead instead of 0
  const saveDraft = useCallback(() => {
    try { sessionStorage.setItem(draftKey(id), JSON.stringify({ ...draftRef.current, cur: playheadKnown.current ? curRef.current : (d0.cur ?? null), filename: recNameRef.current || d0.filename, savedAt: Date.now() })); } catch { /* storage unavailable: nothing is kept */ }
  }, [id, d0.cur]);
  useEffect(() => { saveDraft(); }, [inF, outF, preset, twoClips, stack, clipB, name, cropPos, tplId, ltText, title, rec?.filename, saveDraft]);
  useEffect(() => { window.addEventListener("pagehide", saveDraft); return () => { window.removeEventListener("pagehide", saveDraft); saveDraft(); }; }, [saveDraft]);   // playhead position: when leaving
  useEffect(() => {          // a restored bottom clip: look again at its preview file right away (it may have been rebuilt since)
    const b = d0.clipB; if (!b) return;
    let alive = true;
    api<Timeline>("GET", `/api/recordings/${b.rid}/timeline`).then((t) => {
      const ch = t.chunks.find((c) => c.recording_id === b.rid);
      if (alive && ch) setClipB((p) => (p && p.rid === b.rid ? { ...p, gen: ch.generation, chunkStart: ch.start, nFrames: ch.n_frames, proxyReady: ch.proxy_status === "ready" && ch.frames_exact } : p));
    }).catch(() => { /* the bottom clip's own check keeps trying */ });
    return () => { alive = false; };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { try { sessionStorage.setItem(PIECES_KEY, JSON.stringify(pieces)); } catch { /* storage unavailable: the list lasts for this page only */ } }, [pieces]);

  // Another recording as Video A: the layout, text, title and Video B move with it. Marks already made on that recording are kept.
  const changeClipA = (newId: number) => {
    try {
      sessionStorage.setItem(draftKey(String(newId)), JSON.stringify({ ...loadDraft(String(newId)), preset, twoClips, stack, clipB, name, title, tplId, ltText }));
    } catch { /* storage unavailable: the other recording opens with its own settings */ }
    nav(`/rec/${newId}`);
  };

  // ---- timeline bar scrubbing
  const scrub = (e: React.PointerEvent) => {
    const t = tlRef.current; const bar = barRef.current; if (!t || !bar) return;
    const r = bar.getBoundingClientRect();
    const a0 = viewWin ? viewWin.a : t.start, n0 = viewWin ? viewWin.n : t.end - t.start;
    seekAbs(a0 + clamp((e.clientX - r.left) / r.width, 0, 1) * n0);
  };

  const parseTc = (s: string): number | null => (tl ? tcToAbsolute(s, fps, drop, tl.start, tl.end) : null);
  const commitTc = (kind: "in" | "out" | "go", s: string) => {
    const a = parseTc(s);
    if (a === null) { setMsg({ ok: false, text: `“${s}” is not a valid timecode inside this timeline (${tl ? tc(tl.start) + " – " + tc(tl.end - 1) : ""})` }); return; }
    setMsg(null);
    if (kind === "in") { setIn(a); seekAbs(a); } else if (kind === "out") { setOut(a); seekAbs(a); } else seekAbs(a);
  };

  // ---- export
  const marksOk = inF !== null && outF !== null && outF >= inF;
  const nFrames = marksOk ? outF! - inF! + 1 : 0;
  const involved = tl ? tl.chunks.filter((c) => marksOk && c.end > inF! && c.start <= outF!) : [];
  const notReady = involved.filter((c) => c.proxy_status !== "ready" || !c.frames_exact);

  const requestProxies = async () => {
    for (const c of tl?.chunks || []) if (c.proxy_status !== "ready") { try { await api("POST", `/api/recordings/${c.recording_id}/proxy`); } catch { /* ignore */ } }
    setMsg({ ok: true, text: "Preview files are being prepared. This page updates automatically." });
  };

  const addPiece = () => {
    if (!marksOk || inF === null || outF === null || !rec) return;
    const p: Piece = { recording_id: Number(id), filename: rec.filename, in_frame: inF, out_frame: outF + 1, n_frames: nFrames, in_tc: tc(inF), out_tc: tc(outF), fps: `${fps.num}/${fps.den}` };
    setPieces((l) => [...l, p]); setIn(null); setOut(null);
    setMsg({ ok: true, text: `Piece ${pieces.length + 1} added. Mark the next range (here or in another recording), then export.` });
  };
  const movePiece = (i: number, d: number) => setPieces((l) => { const j = i + d; if (j < 0 || j >= l.length) return l; const c = [...l]; [c[i], c[j]] = [c[j], c[i]]; return c; });
  const removePiece = (i: number) => setPieces((l) => l.filter((_, k) => k !== i));
  // what will be exported: the saved pieces, plus the current marks when they are set
  const currentPiece: Piece | null = marksOk && inF !== null && outF !== null && rec
    ? { recording_id: Number(id), filename: rec.filename, in_frame: inF, out_frame: outF + 1, n_frames: nFrames, in_tc: tc(inF), out_tc: tc(outF), fps: `${fps.num}/${fps.den}` } : null;
  const all = currentPiece ? [...pieces, currentPiece] : pieces;
  const allFrames = all.reduce((a, p) => a + p.n_frames, 0);
  const rates = new Set(all.map((p) => p.fps));
  const stackedOk = !useB || (!!clipB && clipB.proxyReady && bFrames(clipB) > 0);
  const canExport = all.length > 0 && rates.size <= 1 && (all.length > 1 || notReady.length === 0) && stackedOk;
  const getA = useCallback(() => vref.current, []);

  const doExport = async () => {
    if (!all.length) return;
    setBusy(true); setMsg(null);
    try {
      const range = all.length === 1 ? { anchor_recording_id: all[0].recording_id, in_frame: all[0].in_frame, out_frame: all[0].out_frame }
        : { pieces: all.map((p) => ({ recording_id: p.recording_id, in_frame: p.in_frame, out_frame: p.out_frame })) };
      const stacked = stackish && (!useB || (clipB && clipB.inF !== null && clipB.outF !== null))
        ? { ...stack, layout: sideLayout ? "side" : "vertical", pane: preset === "sideleft" ? "left" : "right", audio: useB ? stack.audio : "a", text_lines: stack.text_lines.filter((l) => l.text.trim()), text: stack.text_lines.map((l) => l.text.trim()).filter(Boolean).join(" "),
            clip_b: useB && clipB ? { recording_id: clipB.rid, in_frame: clipB.inF!, out_frame: clipB.outF! + 1 } : undefined } : undefined;
      const r = await api<ExportRow>("POST", "/api/exports", { ...range, preset: preset === "stacked" ? "vertical" : sideLayout ? "landscape" : preset, crop_pos: cropMode ? cropPos : 0.5, name: name || null, title: title || null,
        branding_template_id: tplId === "" ? null : tplId, lower_third_text: tplId !== "" && ltText ? ltText : null, stack: stacked });
      setPieces([]); setIn(null); setOut(null);
      setMsg({ ok: true, text: r.deduplicated ? `This exact clip was already requested (export #${r.id}).` : `Export #${r.id} queued.` });
      setTimeout(() => nav(`/exports/${r.id}`), 900);
    } catch (e) {
      const ae = e as ApiError;
      setMsg({ ok: false, text: ae.code === "missing_chunk" ? `Cannot export: ${ae.message}. A recording needed for this clip is missing, so AirCast will not create an incomplete clip.` : ae.message });
    } finally { setBusy(false); }
  };

  if (err) return <div><Link to="/recordings">‹ Recordings</Link><div className="error" role="alert">{err}</div></div>;
  if (!tl || !rec || !chunk) return <PageSkel variant="editor" />;
  const total = tl.end - tl.start;
  const vs = viewWin ? viewWin.a : tl.start, vn = viewWin ? viewWin.n : total;           // the range the timeline bar shows
  const pct = (a: number) => `${clamp(((a - vs) / vn) * 100, 0, 100)}%`;
  const inView = (a: number) => a >= vs && a <= vs + vn;
  const proxyReady = chunk.proxy_status === "ready";
  const isWin = proxyReady && winsOf(chunk).length > 0;
  const hms = (sec: number) => { const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), x = Math.floor(sec % 60); return `${h ? h + ":" + String(m).padStart(2, "0") : m}:${String(x).padStart(2, "0")}`; };
  const reloadTl = async () => { try { setTl(await api<Timeline>("GET", `/api/recordings/${id}/timeline`)); } catch { /* the next poll will */ } };
  const extendPart = async (dir: -1 | 1) => {
    if (!activeWin) return;
    const step = Math.round(120 * fv);
    const a = dir < 0 ? Math.max(0, activeWin.start - step) : activeWin.start, b = dir > 0 ? Math.min(chunk.n_frames, activeWin.start + activeWin.n + step) : activeWin.start + activeWin.n;
    if (a === activeWin.start && b === activeWin.start + activeWin.n) { setWinMsg("This part already reaches the end of the recording."); return; }
    try { await api("POST", `/api/recordings/${chunk.recording_id}/proxy-window`, { start_frame: a, end_frame: b }); setWinMsg(""); await reloadTl(); }
    catch (e: any) { setWinMsg(e.message); }
  };
  // a click on the picture strip: go there if a preview covers it, otherwise prepare a one-minute preview around that time first
  const pickFromStrip = async (abs: number) => {
    const local = abs - chunk.start;
    const covered = proxyReady && (chunk.full_ready || winsOf(chunk).some((w) => local >= w.start && local < w.start + w.n));
    if (covered) { seekAbs(abs); return; }
    const now = Date.now();
    if (now - lastAsk.current.t < 3000 && Math.abs(local - lastAsk.current.local) < Math.round(30 * fv)) { focusRef.current = abs; setCur(abs); return; }     // already asked for this place
    lastAsk.current = { t: now, local };
    try {
      const a = Math.max(0, local - Math.round(20 * fv)), b = Math.min(chunk.n_frames, local + Math.round(40 * fv));     // 20 s before, 40 s after: about a minute, so it is ready fast
      await api("POST", `/api/recordings/${chunk.recording_id}/proxy-window`, { start_frame: a, end_frame: b });
      focusRef.current = abs; setCur(abs); setWinMsg("Preparing a preview around that time. It starts as soon as it is ready."); await reloadTl();
    } catch (e: any) { setWinMsg(e.message); }
  };
  pickRef.current = pickFromStrip;
  const loadFull = async () => {
    try { await api("POST", `/api/recordings/${chunk.recording_id}/proxy`); setWinMsg(""); await reloadTl(); }
    catch (e: any) { setWinMsg(e.message); }
  };

  const videoA = (
        <div className="videobox" data-tour="video" ref={boxRef} style={{ aspectRatio: String(tl.display_aspect || 16 / 9) }}>
          {proxyReady
            ? <video ref={vref} key={`${chunk.recording_id}-${chunk.generation}-${activeWin?.id ?? "full"}`} src={activeWin ? `/api/recordings/${chunk.recording_id}/chunk/${activeWin.id}?g=${chunk.generation}` : `/api/recordings/${chunk.recording_id}/proxy?g=${chunk.generation}`} preload="auto"
                onLoadedMetadata={onLoadedMeta} onSeeked={drawCrop} onLoadedData={drawCrop} onEnded={onEnded} onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onClick={togglePlay} />
            : <div className="novideo preparing">
                <div>{chunk.proxy_queued ? "Waiting for a free slot to prepare the preview" : "Preparing the preview"} for {chunk.filename}…</div>
                {typeof chunk.proxy_progress === "number" && <div className="bar"><div style={{ width: `${Math.round(chunk.proxy_progress * 100)}%` }} /></div>}
                {canNotify && (notifyOn
                  ? <div className="small">✔ You will get a sound and a notification when it is ready.</div>
                  : <button onClick={askNotify}>Notify me when ready</button>)}
                <div className="small">{typeof chunk.proxy_progress === "number" ? `${Math.round(chunk.proxy_progress * 100)}% — ` : ""}This only happens the first time a recording is opened; the preview then stays ready.</div>
              </div>}
          {cropMode && proxyReady && (
            <div className="cropbox" style={{ left: `${cropPos * (1 - cropFrac) * 100}%`, width: `${cropFrac * 100}%` }}
              onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture?.(e.pointerId); dragCrop(e); }}
              onPointerMove={(e) => e.buttons === 1 && dragCrop(e)} title="Drag to position the 9:16 crop">{guides && preset === "vertical" && <div className="safezone" />}</div>
          )}
          <div className="overlay mono">{tc(cur)}</div>
        </div>
  );
  const controlsA = (
    <>
      <div className="btnrow" style={{ flexWrap: "wrap", alignItems: "center", marginBottom: 6 }}>
        <button className="ghost" onClick={() => boxRef.current?.requestFullscreen?.()} title="Full screen (Esc to leave)">⛶ Full screen</button>
        <MpvOpen rec={rec} chunk={chunk} cur={cur} fps={fv} />
      </div>
      <div className="transport" data-tour="transport">
        <button onClick={() => seekAbs(cur - Math.round(fv))} title="Back 1 second (Shift+←)">⏪ 1s</button>
        <button onClick={() => seekAbs(cur - 1)} title="Back 1 frame (←)">◀ 1f</button>
        <button className="primary" onClick={togglePlay} title="Play / pause (Space)">{playing ? "❚❚ Pause" : "▶ Play"}</button>
        <button onClick={() => seekAbs(cur + 1)} title="Forward 1 frame (→)">1f ▶</button>
        <button onClick={() => seekAbs(cur + Math.round(fv))} title="Forward 1 second (Shift+→)">1s ⏩</button>
        <span className="spacer" />
        <span className="mono big">{tc(cur)}</span>
        <span className="muted"> frame {cur - tl.start} of {total}</span>
      </div>

      <div style={{ display: "flex", gap: 6, alignItems: "stretch" }}>
        {viewWin && activeWin && <button className="ghost" disabled={activeWin.start <= 0} onClick={() => extendPart(-1)} title="Load 2 more minutes before this part">◀ 2 min</button>}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="timeline" data-tour="timeline" style={viewWin ? { height: 88 } : undefined} role="slider" tabIndex={0} aria-label="Timeline: arrow keys move one frame" aria-valuemin={0} aria-valuemax={vn} aria-valuenow={clamp(cur - vs, 0, vn)} aria-valuetext={tc(cur)} ref={barRef} onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture?.(e.pointerId); scrub(e); }} onPointerMove={(e) => e.buttons === 1 && scrub(e)}>
            {!viewWin && tl.chunks.slice(1).map((c) => <div key={c.recording_id} className="tick" style={{ left: pct(c.start) }} title="chunk boundary" />)}
            {!viewWin && tl.chunks.flatMap((c) => winsOf(c).map((w) => (
              <div key={`w${w.id}`} title="loaded part" style={{ position: "absolute", top: 0, bottom: 0, left: pct(c.start + w.start), width: `${(w.n / vn) * 100}%`, background: "rgba(60,140,255,.25)", pointerEvents: "none" }} />
            )))}
            {marksOk && <div className="range" style={{ left: pct(inF!), width: `${clamp(((Math.min(outF! + 1, vs + vn) - Math.max(inF!, vs)) / vn) * 100, 0, 100)}%` }} />}
            {inF !== null && inView(inF) && <div className="mark in" style={{ left: pct(inF) }} />}
            {outF !== null && inView(outF + 1) && <div className="mark out" style={{ left: pct(outF + 1) }} />}
            <div className="playhead" style={{ left: pct(cur) }} />
          </div>
          {viewWin && activeWin && (
            <div className="muted mono small" style={{ display: "flex", justifyContent: "space-between", marginTop: 2 }}>
              {[0, 0.25, 0.5, 0.75, 1].map((f) => <span key={f}>{hms((activeWin.start + f * activeWin.n) / fv)}</span>)}
            </div>
          )}
        </div>
        {viewWin && activeWin && <button className="ghost" disabled={activeWin.start + activeWin.n >= chunk.n_frames} onClick={() => extendPart(1)} title="Load 2 more minutes after this part">2 min ▶</button>}
      </div>

      <FrameStrip rid={chunk.recording_id} gen={chunk.generation} startFrame={chunk.start} nFrames={chunk.n_frames} fps={fv} cur={cur} tc={tc} onPick={pickFromStrip} />

      <div className="marks" data-tour="marks">
        <div><button onClick={() => setIn(cur)}>Set In (I)</button> <input className="tc mono" value={tcIn} placeholder="HH:MM:SS:FF" onChange={(e) => setTcIn(e.target.value)} onKeyDown={(e) => e.key === "Enter" && commitTc("in", tcIn)} onBlur={() => tcIn && tcIn !== (inF !== null ? tc(inF) : "") && commitTc("in", tcIn)} /> <button disabled={inF === null} onClick={() => inF !== null && seekAbs(inF)} title="Go to In (Q)">Go</button></div>
        <div><button onClick={() => setOut(cur)}>Set Out (O)</button> <input className="tc mono" value={tcOut} placeholder="HH:MM:SS:FF" onChange={(e) => setTcOut(e.target.value)} onKeyDown={(e) => e.key === "Enter" && commitTc("out", tcOut)} onBlur={() => tcOut && tcOut !== (outF !== null ? tc(outF) : "") && commitTc("out", tcOut)} /> <button disabled={outF === null} onClick={() => outF !== null && seekAbs(outF)} title="Go to Out (W)">Go</button></div>
        <div>Go to timecode <input className="tc mono" value={tcGo} placeholder="HH:MM:SS:FF" onChange={(e) => setTcGo(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { commitTc("go", tcGo); setTcGo(""); } }} /></div>
        <div><button onClick={() => { setIn(null); setOut(null); }}>Clear marks</button></div>
      </div>
      <p className="muted small">Keys: Space play/pause · ←/→ one frame · Shift+←/→ one second · I / O set In / Out · Q / W go to In / Out. Chunk boundaries are shown as ticks; playback continues across them.</p>
    </>
  );

  return (
    <div className="workspace">
    <AssetLibrary current={Number(id)} marks={{ inF, outF }} />
    <div className="editor">
      {restored && (
        <div className="okbox">✎ Your marks and settings from your earlier visit to this recording were restored.{" "}
          <button onClick={startFresh}>Start fresh</button>{" "}<button onClick={() => setRestored(false)}>Keep</button></div>)}
      <div className="crumbs"><Link to="/recordings">‹ Recordings</Link> / <b>{rec.filename}</b>{tl.chunks.length > 1 && <span className="muted"> · continuous with {tl.chunks.length - 1} neighbouring chunk(s)</span>}</div>
      <MpvStaged recId={Number(id)} pieces={pieces} setPieces={setPieces} reserved={currentPiece ? 1 : 0} onDone={(text) => setMsg({ ok: true, text })} />
      {tl.warnings.map((w, i) => <div key={i} className="warnbox">⚠ {w.side === "before" ? "Previous" : "Next"} recording is not continuous with this one: {w.message}. Clips cannot cross that point.</div>)}
      {!tl.has_timecode && <div className="warnbox">This recording has no timecode; times shown are relative to the start of the file and chunk continuity cannot be verified.</div>}
      {readyNote && <div className="okbox">✔ Preview is ready. You can now mark In and Out.</div>}
      {(isWin || chunk.windows_building) && !chunk.full_ready && (
        <div role="status" style={{ background: "rgba(60,140,255,.12)", border: "1px solid rgba(60,140,255,.35)", borderRadius: 8, padding: "8px 12px", margin: "8px 0", display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <span><b>Loaded parts</b> <span className="muted small">(time from the start of the file)</span></span>
          {wsNow.map((w) => <button key={w.id} className={w.id === activeWin?.id ? "primary" : "ghost"} onClick={() => seekAbs(chunk.start + w.start + Math.min(Math.round(30 * fv), Math.floor(w.n / 2)))}>{hms(w.start / fv)}–{hms((w.start + w.n) / fv)}</button>)}
          <button className="ghost" onClick={() => setZoomLoaded(!zoomLoaded)} title="Zoom the timeline to the loaded part, or show the whole recording">{zoomLoaded ? "Show whole recording" : "Zoom to this part"}</button>
          <button className="ghost" onClick={() => setShowAdd(true)}>Add another part</button>
          {activeWin && <button className="ghost" onClick={() => extendPart(-1)}>Extend this part 2 min before</button>}
          {activeWin && <button className="ghost" onClick={() => extendPart(1)}>Extend this part 2 min after</button>}
          <button className="ghost" onClick={loadFull} disabled={chunk.full_building} title="Prepare the whole recording instead. This takes longer.">{chunk.full_building ? "Preparing the full recording…" : "Load full recording"}</button>
          {chunk.windows_building && <span className="muted small">Preparing another part…</span>}
          {winMsg && <span className="muted small">{winMsg}</span>}
        </div>
      )}
      {showAdd && <ChunkDialog rec={{ id: chunk.recording_id, filename: chunk.filename } as Recording} onClose={() => setShowAdd(false)}
        onDone={async (s0) => { focusRef.current = chunk.start + Math.round(s0 * fv); setShowAdd(false); await reloadTl(); }} />}
      {notReady.length > 0 && <div className="warnbox">Preview files for {notReady.map((c) => c.filename).join(", ")} are not ready yet (frame counts are verified while they are built). <button onClick={requestProxies}>Prepare now</button></div>}

      <LayoutPicker preset={preset} twoClips={twoClips} onPick={(p, two) => { setPreset(p); if (two !== undefined) setTwoClips(two); }} />
      <div className={useB ? "stage dual" : "stage"}>
        {stackish
          ? <div className={useB ? "leftcol duo" : "leftcol"}>
              <div className="leftcol">
                <ChangeClipA current={Number(id)} name={rec.filename} onPick={changeClipA} />
                {videoA}
                {controlsA}
              </div>
              {useB && <ClipBPlayer b={clipB} setB={setClipB} bref={bref} ctl={bctl} />}
            </div>
          : <div className="leftcol">
              {videoA}
              {controlsA}
            </div>}
        <div className="side" data-tour="export-panel">
          <h3>Export</h3>
          <div className="btnrow"><button onClick={suggest}>Suggest moments (loud sound)</button><span className="muted small">{hint}</span></div>
          <div className="btnrow" style={{ flexWrap: "wrap" }}>{moments.filter((m) => m.rid === chunk?.recording_id).map((m) => (
            <button key={m.second} onClick={() => { const v = vref.current; if (v) v.currentTime = Math.max(0, m.second - 3); }}>{Math.floor(m.second / 60)}:{String(m.second % 60).padStart(2, "0")} in file</button>))}</div>
          {cropMode && (<>
            <label><input type="checkbox" checked={guides} onChange={(ev) => setGuides(ev.target.checked)} /> Safe-zone guide (on screen only)</label>
            {chunk && <button onClick={autoCrop}>Auto position on faces</button>}
            <div className="cropctl">
              <canvas ref={canvasRef} width={preset === "square" ? 220 : 162} height={preset === "square" ? 220 : 288} className="cropprev" />
              <div>
                <div className="muted small">Crop position (what viewers will see). Drag the frame on the video or use the slider.</div>
                <input type="range" min={0} max={100} value={Math.round(cropPos * 100)} onChange={(e) => setCropPos(+e.target.value / 100)} />
                <div className="btnrow"><button onClick={() => setCropPos(0)}>Left</button><button onClick={() => setCropPos(0.5)}>Centre</button><button onClick={() => setCropPos(1)}>Right</button><span className="muted small">{Math.round(cropPos * 100)}%</span></div>
              </div>
            </div>
          </>)}
          {stackish && <StackedPanel layout={sideLayout ? "side" : "vertical"} paneLeft={preset === "sideleft"} twoClips={twoClips} setTwoClips={setTwoClips} cfg={stack} setCfg={setStack} b={clipB} bref={bref} ctl={bctl} getA={getA}
            a={{ inF: all.length ? all[0].in_frame : null, outF: all.length ? all[all.length - 1].out_frame - 1 : null, cur, frames: allFrames, fps: fv }} seekA={seekAbs} />}
          <label>Title (optional now, required to submit)<input value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} placeholder="Post title" /></label>
          <label>Branding
            <select value={tplId} onChange={(e) => setTplId(e.target.value ? Number(e.target.value) : "")}>
              <option value="">No branding</option>
              {templates.map((t) => <option key={t.id} value={t.id}>{t.name}{t.is_default ? " (default)" : ""}</option>)}
            </select>
          </label>
          {tplId !== "" && templates.find((t) => t.id === tplId)?.lower_third && (
            <label>Lower-third text (optional)<input value={ltText} maxLength={160} onChange={(e) => setLtText(e.target.value)} placeholder="e.g. முதலமைச்சர் | Chief Minister" /></label>
          )}
          <label>Name (optional)<input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="e.g. Minister statement" /></label>
          <div className="summary">
            <div>In: <span className="mono">{inF !== null ? tc(inF) : "—"}</span></div>
            <div>Out (last frame): <span className="mono">{outF !== null ? tc(outF) : "—"}</span></div>
            <div>Length: <b>{marksOk ? fmtDuration(nFrames, fps) : "—"}</b></div>
            {marksOk && involved.length > 1 && <div className="muted small">Spans {involved.length} recordings; they will be joined automatically.</div>}
          </div>
          {inF !== null && outF !== null && outF < inF && <div className="error" role="alert">Out is before In.</div>}
          <button data-tour="pieces" disabled={!marksOk} onClick={addPiece} title="Keep this range and mark another one to join after it">＋ Add as piece</button>
          {all.length > 0 && <div className="pieces">
            <b>Clip = {all.length} piece{all.length > 1 ? "s" : ""}, {fmtDuration(allFrames, fps)}</b>
            {pieces.map((p, i) => <div key={i} className="piece">
              <span><span className="muted small">{i + 1}.</span> {p.filename}<div className="mono small">{p.in_tc} → {p.out_tc} · {p.n_frames} frames</div></span>
              <span className="actions"><button aria-label="Move piece up" title="Move up" onClick={() => movePiece(i, -1)} disabled={i === 0}>↑</button><button aria-label="Move piece down" title="Move down" onClick={() => movePiece(i, 1)} disabled={i === pieces.length - 1}>↓</button><button aria-label="Remove piece" title="Remove" onClick={() => removePiece(i)}>✕</button></span>
            </div>)}
            {currentPiece && <div className="piece muted small">{all.length}. current marks (added automatically)</div>}
            {rates.size > 1 && <div className="error" role="alert">The pieces have different frame rates. They cannot be joined.</div>}
            {pieces.length > 0 && <button onClick={() => setPieces([])}>Clear all pieces</button>}
          </div>}
          {msg && !msg.ok && <div className="error" role="alert">{msg.text}</div>}
          <OkToast text={msg?.ok ? msg.text : ""} />
          <button className="primary" data-tour="export-btn" disabled={!canExport || busy} aria-busy={busy} aria-describedby="export-why" onClick={doExport}>{busy ? "Starting export…" : `Export clip${all.length > 1 ? ` (${all.length} pieces)` : ""}`}</button>
          <p id="export-why" className="whynot" role="status">{busy || canExport ? "" : !all.length ? "To enable Export: press I and O (or Set In / Set Out) to mark the part you want." : rates.size > 1 ? "The pieces have different frame rates and cannot be joined." : (all.length <= 1 && notReady.length > 0) ? "The preview is still being prepared. Export unlocks when it is ready." : "Finish the layout settings above to enable Export."}</p>
          <p className="muted small">The clip is cut from the original recording (not from this preview). You will review the result before anything is published.</p>
        </div>
      </div>
    </div>
    </div>
  );
}
