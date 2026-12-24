import { useEffect } from "react";

/* Drag to size: the side menu (its right edge) and cards (bottom-right corner). Saved per browser; double-click resets. */
const KEYS = ["--nav-w", "--card-w", "--thumb-h"] as const;
const root = () => document.documentElement;
const clamp = (v: number, a: number, b: number) => Math.round(Math.min(b, Math.max(a, v)));
function put(k: string, v: number | null) {
  if (v === null) root().style.removeProperty(k); else root().style.setProperty(k, v + "px");
  if (k === "--card-w") root().toggleAttribute("data-cardw", v !== null);
  try { if (v === null) localStorage.removeItem("size" + k); else localStorage.setItem("size" + k, String(v)); } catch { /* storage blocked */ }
}
function drag(e: { clientX: number; clientY: number }, move: (dx: number, dy: number) => void) {
  const x = e.clientX, y = e.clientY;
  const mv = (m: PointerEvent) => move(m.clientX - x, m.clientY - y);
  const up = () => { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up); root().style.userSelect = ""; };
  root().style.userSelect = "none";
  window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", up);
}
function cornerCard(e: MouseEvent): HTMLElement | null {
  const c = (e.target as HTMLElement).closest?.<HTMLElement>(".thumbcard");
  if (!c) return null;
  const r = c.getBoundingClientRect();
  return r.right - e.clientX < 20 && r.bottom - e.clientY < 20 ? c : null;
}

export default function Resizers() {
  useEffect(() => {
    for (const k of KEYS) { try { const v = Number(localStorage.getItem("size" + k)); if (v) put(k, v); } catch { /* storage blocked */ } }
    const down = (e: PointerEvent) => {
      const c = e.button === 0 ? cornerCard(e) : null;
      if (!c) return;
      e.preventDefault();
      const w = c.offsetWidth, h = c.querySelector<HTMLElement>(".thumbimg")?.offsetHeight ?? 160;
      drag(e, (dx, dy) => { put("--card-w", clamp(w + dx, 200, 720)); put("--thumb-h", clamp(h + dy, 90, 480)); });
    };
    // the corner is a handle: it must not open the card
    const click = (e: MouseEvent) => { if (cornerCard(e)) { e.preventDefault(); e.stopPropagation(); } };
    const dbl = (e: MouseEvent) => { if (cornerCard(e)) { put("--card-w", null); put("--thumb-h", null); } };
    window.addEventListener("pointerdown", down, true); window.addEventListener("click", click, true); window.addEventListener("dblclick", dbl, true);
    return () => { window.removeEventListener("pointerdown", down, true); window.removeEventListener("click", click, true); window.removeEventListener("dblclick", dbl, true); };
  }, []);
  return <div className="side-grip" title="Drag to resize the menu. Double-click to reset." onDoubleClick={() => put("--nav-w", null)}
    onPointerDown={(e) => { e.preventDefault(); const w = document.getElementById("sidebar")?.offsetWidth ?? 256; drag(e, (dx) => put("--nav-w", clamp(w + dx, 190, 420))); }} />;
}
