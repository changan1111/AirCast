import { useRef } from "react";

export type Preset = "landscape" | "vertical" | "square" | "stacked" | "side" | "sideleft";

interface Opt {
  id: string; preset: Preset; two?: boolean;           // two: for the news layouts, whether this card means one clip or two
  group: string; title: string; spec: string; use: string;
  w: number; h: number; boxes: { x: number; y: number; w: number; h: number; k: "a" | "b" | "t" | "v" }[];   // drawing, in a w x h box
}

const T = (x: number, y: number, w: number, h: number) => ({ x, y, w, h, k: "t" as const });
const A = (x: number, y: number, w: number, h: number) => ({ x, y, w, h, k: "a" as const });
const B = (x: number, y: number, w: number, h: number) => ({ x, y, w, h, k: "b" as const });
const V = (x: number, y: number, w: number, h: number) => ({ x, y, w, h, k: "v" as const });

export const LAYOUTS: Opt[] = [
  { id: "landscape", preset: "landscape", group: "One clip", title: "16:9 landscape", spec: "1920×1080 · 1 clip", use: "YouTube, TV", w: 64, h: 36, boxes: [A(0, 0, 64, 36)] },
  { id: "vertical", preset: "vertical", group: "One clip", title: "9:16 vertical", spec: "1080×1920 · 1 clip, movable crop", use: "Shorts, Reels", w: 36, h: 64, boxes: [V(0, 0, 36, 64)] },
  { id: "square", preset: "square", group: "One clip", title: "1:1 square", spec: "1080×1080 · 1 clip, movable crop", use: "Feed posts", w: 48, h: 48, boxes: [V(0, 0, 48, 48)] },
  { id: "stacked", preset: "stacked", group: "9:16 with text row", title: "9:16 stacked", spec: "1080×1920 · 2 clips + text row", use: "Shorts, Reels", w: 36, h: 64, boxes: [A(0, 0, 36, 22), T(0, 22, 36, 8), B(0, 30, 36, 34)] },
  { id: "side1", preset: "side", two: false, group: "16:9 news, text pane right", title: "News · pane right", spec: "1920×1080 · 1 clip + text pane", use: "YouTube, TV", w: 64, h: 36, boxes: [A(0, 0, 36, 36), T(36, 0, 28, 36)] },
  { id: "side2", preset: "side", two: true, group: "16:9 news, text pane right", title: "News · pane right", spec: "1920×1080 · 2 clips + text pane", use: "YouTube, TV", w: 64, h: 36, boxes: [A(0, 0, 36, 18), B(0, 18, 36, 18), T(36, 0, 28, 36)] },
  { id: "left1", preset: "sideleft", two: false, group: "16:9 news, text pane left", title: "News · pane left", spec: "1920×1080 · 1 clip + text pane", use: "YouTube, TV", w: 64, h: 36, boxes: [T(0, 0, 28, 36), A(28, 0, 36, 36)] },
  { id: "left2", preset: "sideleft", two: true, group: "16:9 news, text pane left", title: "News · pane left", spec: "1920×1080 · 2 clips + text pane", use: "YouTube, TV", w: 64, h: 36, boxes: [T(0, 0, 28, 36), A(28, 0, 36, 18), B(28, 18, 36, 18)] },
];
const COLORS = { a: "#2f6fe0", b: "#12a07a", t: "#e0524f", v: "#2f6fe0" };
const LABEL = { a: "A", b: "B", t: "Aa", v: "" };

/** Radio cards: a small drawing of each screen layout with its size and what it is for. Picking one sets the format (and, for the news layouts, one or two clips). */
export default function LayoutPicker({ preset, twoClips, onPick }: { preset: Preset; twoClips: boolean; onPick: (preset: Preset, two?: boolean) => void }) {
  const groups = Array.from(new Set(LAYOUTS.map((l) => l.group)));
  const dlg = useRef<HTMLDialogElement>(null);
  const cur = LAYOUTS.find((l) => l.preset === preset && (l.two === undefined || l.two === twoClips));
  return (<>
    <div className="layoutbar">
      <span>Layout: <b>{cur?.title}</b> <span className="muted small">{cur?.spec}</span></span>
      <button onClick={() => dlg.current?.showModal()}>Change layout</button>
    </div>
    <dialog ref={dlg} className="layoutdlg" aria-label="Choose a screen layout">
    <div className="layoutpick" role="radiogroup" aria-label="Screen layout">
      {groups.map((g) => (
        <div key={g} className="lpgroup">
          <div className="lpgtitle">{g}</div>
          <div className="lpcards">
            {LAYOUTS.filter((l) => l.group === g).map((l) => {
              const on = l.preset === preset && (l.two === undefined || l.two === twoClips);
              return (
                <label key={l.id} className={"lpcard" + (on ? " on" : "")} onClick={(e) => { if (e.detail > 0) dlg.current?.close(); }}>
                  <input type="radio" name="screenlayout" checked={on} onChange={() => onPick(l.preset, l.two)} />
                  <svg viewBox={`0 0 ${l.w} ${l.h}`} width={l.w * 1.3} height={l.h * 1.3} aria-hidden="true">
                    <rect x={0} y={0} width={l.w} height={l.h} fill="#dbe5f6" />
                    {l.boxes.map((b, i) => (
                      <g key={i}>
                        <rect x={b.x + 0.5} y={b.y + 0.5} width={b.w - 1} height={b.h - 1} fill={COLORS[b.k]} rx={1.5} />
                        {LABEL[b.k] && <text x={b.x + b.w / 2} y={b.y + b.h / 2 + 3} fontSize={b.k === "t" ? 7 : 9} fill="#fff" textAnchor="middle" fontWeight="700">{LABEL[b.k]}</text>}
                      </g>))}
                  </svg>
                  <div className="lptitle">{l.title}</div>
                  <div className="lpspec">{l.spec}</div>
                  <div className="lpuse">{l.use}</div>
                </label>);
            })}
          </div>
        </div>))}
    </div>
    <button onClick={() => dlg.current?.close()}>Close</button>
    </dialog>
  </>);
}
