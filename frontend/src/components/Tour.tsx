import { createContext, ReactNode, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router-dom";
import { useAuth } from "../auth";
import { useDialog } from "./Feedback";
import Shortcuts from "./Shortcuts";
import { TOURS, TourStep, tourForPath } from "../tours";

const SEEN = (id: string) => `aircast.tour.seen.${id}`;
const getSeen = (id: string) => { try { return localStorage.getItem(SEEN(id)) === "1"; } catch { return true; } };
const setSeen = (id: string) => { try { localStorage.setItem(SEEN(id), "1"); } catch { /* ignore */ } };
const resetSeen = () => { try { Object.keys(localStorage).filter((k) => k.startsWith("aircast.tour.seen.")).forEach((k) => localStorage.removeItem(k)); } catch { /* ignore */ } };

interface Ctx { start: (id: string) => void; stop: () => void; active: boolean; resetAll: () => void; }
const TourCtx = createContext<Ctx>({ start: () => undefined, stop: () => undefined, active: false, resetAll: () => undefined });
export const useTour = () => useContext(TourCtx);

interface Box { x: number; y: number; w: number; h: number; }
const PAD = 8;

/** Wraps the app. Draws the dimmed overlay, the highlighted (zoomed) target and the step card. */
export function TourProvider({ children }: { children: ReactNode }) {
  const [run, setRun] = useState<{ id: string; steps: TourStep[] } | null>(null);
  const [i, setI] = useState(0);
  const [box, setBox] = useState<Box | null>(null);
  const [pos, setPos] = useState<{ left: number; top: number; side: string }>({ left: 16, top: 16, side: "bottom" });
  const cardRef = useRef<HTMLDivElement>(null);
  const loc = useLocation();
  const { user } = useAuth();

  const start = useCallback((id: string) => {
    const def = TOURS[id]; if (!def) return;
    // keep centred steps and steps whose target is on screen right now (hides menu items this person's role cannot see)
    const steps = def.steps.filter((s) => !s.target || document.querySelector(s.target));
    if (!steps.some((s) => s.target) && def.steps.some((s) => s.target)) return;
    setI(0); setBox(null); setRun({ id, steps });
  }, []);
  const stop = useCallback(() => { setRun((r) => { if (r) setSeen(r.id); return null; }); }, []);
  const resetAll = useCallback(() => resetSeen(), []);

  // First visit: the app overview once (on the Recordings page), then each page's own tour the first time it is opened.
  useEffect(() => {
    if (!user) return;
    let id = tourForPath(loc.pathname);
    if (!id || getSeen(id)) return;
    if (id === "library" && !getSeen("overview")) { setSeen("overview"); setSeen("library"); id = "overview"; }
    const go = id;
    const t = window.setTimeout(() => start(go), 1200);
    return () => window.clearTimeout(t);
  }, [loc.pathname, user, start]);

  // Close the tour if the person navigates somewhere else.
  const pathRef = useRef(loc.pathname);
  useEffect(() => { if (pathRef.current !== loc.pathname) { pathRef.current = loc.pathname; setRun(null); } }, [loc.pathname]);

  const step = run ? run.steps[i] : undefined;

  // Scroll the target into view, then follow it (handles smooth scroll, resize, and content that moves).
  useEffect(() => {
    if (!step) return;
    const el = step.target ? (document.querySelector(step.target) as HTMLElement | null) : null;
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
    let raf = 0, last = "";
    const tick = () => {
      const t = step.target ? (document.querySelector(step.target) as HTMLElement | null) : null;
      if (t) {
        const r = t.getBoundingClientRect();
        const key = [r.left, r.top, r.width, r.height, window.innerWidth, window.innerHeight].map(Math.round).join(",");
        if (key !== last) { last = key; setBox({ x: r.left - PAD, y: r.top - PAD, w: r.width + PAD * 2, h: r.height + PAD * 2 }); }
      } else if (last !== "none") { last = "none"; setBox(null); }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [step]);

  // Put the card beside the highlighted area, on whichever side has most room, and keep it on screen.
  useLayoutEffect(() => {
    const c = cardRef.current; if (!c || !step) return;
    const cw = c.offsetWidth, ch = c.offsetHeight, vw = window.innerWidth, vh = window.innerHeight, gap = 14;
    if (!box) { setPos({ left: (vw - cw) / 2, top: (vh - ch) / 2, side: "center" }); return; }
    const room = { bottom: vh - (box.y + box.h), top: box.y, right: vw - (box.x + box.w), left: box.x };
    let side = room.bottom >= ch + gap ? "bottom" : room.top >= ch + gap ? "top" : room.right >= cw + gap ? "right" : room.left >= cw + gap ? "left" : "bottom";
    let left = box.x + box.w / 2 - cw / 2, top = box.y + box.h + gap;
    if (side === "top") top = box.y - ch - gap;
    if (side === "right") { left = box.x + box.w + gap; top = box.y + box.h / 2 - ch / 2; }
    if (side === "left") { left = box.x - cw - gap; top = box.y + box.h / 2 - ch / 2; }
    left = Math.max(12, Math.min(left, vw - cw - 12)); top = Math.max(12, Math.min(top, vh - ch - 12));
    setPos((p) => (p.left === left && p.top === top && p.side === side ? p : { left, top, side }));
  }, [box, step, i]);

  const last = !!run && i === run.steps.length - 1;
  const next = useCallback(() => { if (!run) return; if (i >= run.steps.length - 1) stop(); else setI(i + 1); }, [run, i, stop]);
  const back = useCallback(() => { if (i > 0) setI(i - 1); }, [i]);

  useEffect(() => {
    if (!run) return;
    const h = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); stop(); }
      else if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); next(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); back(); }
    };
    window.addEventListener("keydown", h, true);
    return () => window.removeEventListener("keydown", h, true);
  }, [run, next, back, stop]);

  useEffect(() => { if (run) cardRef.current?.querySelector<HTMLButtonElement>("button.primary")?.focus({ preventScroll: true }); }, [run, i]);

  return (
    <TourCtx.Provider value={{ start, stop, active: !!run, resetAll }}>
      {children}
      {run && step && createPortal(
        <div className="tour-root" role="dialog" aria-modal="true" aria-label={step.title}>
          <div className="tour-block" />
          {box
            ? <div key={i} className="tour-spot" style={{ left: box.x, top: box.y, width: box.w, height: box.h }} />
            : <div className="tour-dim" />}
          <div ref={cardRef} className={`tour-card side-${pos.side}`} style={{ left: pos.left, top: pos.top }}>
            <div className="tour-step">{i + 1} of {run.steps.length}</div>
            <h4>{step.title}</h4>
            <p>{step.body}</p>
            <div className="tour-dots" aria-hidden="true">{run.steps.map((_, k) => <span key={k} className={k === i ? "on" : k < i ? "done" : ""} />)}</div>
            <div className="tour-actions">
              <button className="link" onClick={stop}>Skip</button>
              <span style={{ flex: 1 }} />
              {i > 0 && <button onClick={back}>Back</button>}
              <button className="primary" onClick={next}>{last ? "Done" : "Next"}</button>
            </div>
          </div>
        </div>, document.body)}
    </TourCtx.Provider>
  );
}

/** "? Help" button for the header. Starts the tour for the page you are on; the menu also replays the app overview. */
export function HelpButton() {
  const { start, resetAll, active } = useTour();
  const dlg = useDialog();
  const loc = useLocation();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const pageTour = tourForPath(loc.pathname);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h); return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const showKeys = useCallback(() => { setOpen(false); void dlg.show({ title: "Keyboard shortcuts", body: <Shortcuts /> }); }, [dlg]);
  // "?" opens the shortcut list from anywhere (not while typing, not during a tour).
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "?" || active || e.ctrlKey || e.metaKey || e.altKey) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
      if (document.querySelector(".dlg")) return;
      e.preventDefault(); showKeys();
    };
    window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h);
  }, [active, showKeys]);
  const go = (id: string) => { setOpen(false); window.setTimeout(() => start(id), 50); };
  return (
    <div className="helpwrap" ref={ref} data-tour="help">
      <button className="helpbtn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)} title="How to use this page"><span className="q">?</span>Help</button>
      {open && (
        <div className="helpmenu" role="menu">
          {pageTour && <button role="menuitem" onClick={() => go(pageTour)}>Show me how to use this page</button>}
          <button role="menuitem" onClick={() => go("overview")}>App overview</button>
          <button role="menuitem" onClick={showKeys}>Keyboard shortcuts <kbd>?</kbd></button>
          <button role="menuitem" onClick={() => { resetAll(); setOpen(false); }} title="Tours will pop up again the first time you open each page">Show first-time tips again</button>
        </div>
      )}
    </div>
  );
}
