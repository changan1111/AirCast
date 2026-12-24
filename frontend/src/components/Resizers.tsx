import { useEffect, useState } from "react";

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

/* Table columns: drag the right edge of a heading; double-click it to reset. Saved per table. */
const heads = (t: HTMLTableElement) => Array.from(t.tHead?.rows[0]?.cells ?? []);
const colKey = (t: HTMLTableElement) => "cols:" + location.pathname + ":" + heads(t).map((h) => h.textContent).join("|");
function setCols(t: HTMLTableElement, w: number[] | null) {
  t.toggleAttribute("data-cols", !!w);
  heads(t).forEach((h, i) => { h.style.width = w ? w[i] + "px" : ""; });
  t.style.width = w ? w.reduce((a, b) => a + b, 0) + "px" : "";
}
function edgeHead(e: MouseEvent): HTMLTableCellElement | null {
  const h = (e.target as HTMLElement).closest?.<HTMLTableCellElement>("table.grid thead th");
  return h && h.getBoundingClientRect().right - e.clientX < 10 ? h : null;
}
function restoreCols() {
  document.querySelectorAll<HTMLTableElement>("table.grid:not([data-cols])").forEach((t) => {
    try { const w = JSON.parse(localStorage.getItem(colKey(t)) || "null"); if (Array.isArray(w) && w.length === heads(t).length) setCols(t, w); } catch { /* storage blocked */ }
  });
}

export default function Resizers() {
  // Icon-only menu by default; the round arrow opens it. Remembered per browser.
  const [rail, setRail] = useState(() => { try { return localStorage.getItem("rail") !== "0"; } catch { return true; } });
  useEffect(() => { root().toggleAttribute("data-rail", rail); try { localStorage.setItem("rail", rail ? "1" : "0"); } catch { /* storage blocked */ } return () => { root().removeAttribute("data-rail"); }; }, [rail]);
  useEffect(() => {
    for (const k of KEYS) { try { const v = Number(localStorage.getItem("size" + k)); if (v) put(k, v); } catch { /* storage blocked */ } }
    restoreCols();
    const seen = new MutationObserver(restoreCols);
    seen.observe(document.body, { childList: true, subtree: true });
    const down = (e: PointerEvent) => {
      const th = e.button === 0 ? edgeHead(e) : null;
      if (th) {
        e.preventDefault();
        const t = th.closest("table") as HTMLTableElement, start = heads(t).map((h) => h.offsetWidth), i = heads(t).indexOf(th);
        drag(e, (dx) => {
          const w = [...start]; w[i] = clamp(start[i] + dx, 60, 900);
          setCols(t, w);
          try { localStorage.setItem(colKey(t), JSON.stringify(w)); } catch { /* storage blocked */ }
        });
        return;
      }
      const c = e.button === 0 ? cornerCard(e) : null;
      if (!c) return;
      e.preventDefault();
      const w = c.offsetWidth, h = c.querySelector<HTMLElement>(".thumbimg")?.offsetHeight ?? 160;
      drag(e, (dx, dy) => { put("--card-w", clamp(w + dx, 200, 720)); put("--thumb-h", clamp(h + dy, 90, 480)); });
    };
    // the corner is a handle: it must not open the card
    const click = (e: MouseEvent) => { if (cornerCard(e) || edgeHead(e)) { e.preventDefault(); e.stopPropagation(); } };
    const dbl = (e: MouseEvent) => {
      const th = edgeHead(e);
      if (th) { const t = th.closest("table") as HTMLTableElement; setCols(t, null); try { localStorage.removeItem(colKey(t)); } catch { /* storage blocked */ } }
      if (cornerCard(e)) { put("--card-w", null); put("--thumb-h", null); } };
    window.addEventListener("pointerdown", down, true); window.addEventListener("click", click, true); window.addEventListener("dblclick", dbl, true);
    return () => { seen.disconnect(); window.removeEventListener("pointerdown", down, true); window.removeEventListener("click", click, true); window.removeEventListener("dblclick", dbl, true); };
  }, []);
  return (<>
    <button className="rail-toggle" onClick={() => setRail(!rail)} title={rail ? "Show menu names" : "Icons only"} aria-label={rail ? "Show menu names" : "Icons only"}>{rail ? "›" : "‹"}</button>
    <div className="side-grip" title="Drag to resize the menu. Double-click to reset." onDoubleClick={() => put("--nav-w", null)}
    onPointerDown={(e) => { e.preventDefault(); const w = document.getElementById("sidebar")?.offsetWidth ?? 256; drag(e, (dx) => put("--nav-w", clamp(w + dx, 190, 420))); }} />
  </>);
}
