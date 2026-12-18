import { CSSProperties, ReactNode } from "react";
import Icon from "./Icons";

/** Grey shimmering placeholder block. */
export function Skel({ w = "100%", h = 14, r = 6, style }: { w?: number | string; h?: number; r?: number; style?: CSSProperties }) {
  return <span className="skel" aria-hidden="true" style={{ width: w, height: h, borderRadius: r, ...style }} />;
}

/** Placeholder table rows while a list loads. Put inside <tbody>. */
export function SkelRows({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <>
      {Array.from({ length: rows }, (_, r) => (
        <tr key={r} aria-hidden={r > 0 ? "true" : undefined}>
          {Array.from({ length: cols }, (_, c) => (
            <td key={c}>{r === 0 && c === 0 && <span className="sr-only" role="status">Loading…</span>}<Skel w={c === 0 ? "70%" : `${45 + ((r * 7 + c * 13) % 40)}%`} /></td>
          ))}
        </tr>
      ))}
    </>
  );
}

/** Placeholder for a whole page while its data loads. */
export function PageSkel({ variant = "page" }: { variant?: "page" | "editor" }) {
  if (variant === "editor") {
    return (
      <div role="status" aria-label="Loading">
        <Skel w={180} h={22} style={{ marginBottom: 14 }} />
        <div className="stage">
          <div><Skel h={360} r={14} /><Skel h={52} r={10} style={{ marginTop: 14 }} /><Skel h={40} r={10} style={{ marginTop: 10 }} /></div>
          <div className="side"><Skel w={90} h={18} /><Skel h={38} style={{ marginTop: 14 }} /><Skel h={38} style={{ marginTop: 10 }} /><Skel h={90} style={{ marginTop: 10 }} /><Skel h={40} r={10} style={{ marginTop: 14 }} /></div>
        </div>
      </div>
    );
  }
  return (
    <div role="status" aria-label="Loading">
      <Skel w={220} h={24} style={{ marginBottom: 8 }} /><Skel w={340} h={14} style={{ marginBottom: 18 }} />
      <div className="skelcard"><Skel w="40%" h={16} /><Skel style={{ marginTop: 12 }} /><Skel w="85%" style={{ marginTop: 8 }} /><Skel w="60%" style={{ marginTop: 8 }} /></div>
    </div>
  );
}

/** A friendly "nothing here" with an optional next step. Use inside <td colSpan> or on its own. */
export function EmptyState({ icon = "library", title, hint, action }: { icon?: string; title: string; hint?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <span className="eico"><Icon name={icon} /></span>
      <b>{title}</b>
      {hint && <span className="muted">{hint}</span>}
      {action && <span className="eact">{action}</span>}
    </div>
  );
}
