import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

/* ---------------------------------------------------------------- toasts */
type Kind = "ok" | "bad" | "info";
interface ToastItem { id: number; kind: Kind; text: string; }
export interface ToastApi { ok: (t: string) => void; bad: (t: string) => void; info: (t: string) => void; }
const ToastCtx = createContext<ToastApi>({ ok: () => undefined, bad: () => undefined, info: () => undefined });
export const useToast = () => useContext(ToastCtx);

const MARK: Record<Kind, string> = { ok: "✓", bad: "!", info: "i" };

function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);
  const recent = useRef<Record<string, number>>({});
  const drop = useCallback((id: number) => setItems((l) => l.filter((t) => t.id !== id)), []);
  const push = useCallback((kind: Kind, text: string) => {
    const key = kind + text, now = Date.now();
    if (recent.current[key] && now - recent.current[key] < 1000) return;                   // same message twice in a row
    recent.current[key] = now;
    const id = ++seq.current;
    setItems((l) => [...l.slice(-3), { id, kind, text }]);
    window.setTimeout(() => drop(id), kind === "bad" ? 9000 : 5000);
  }, [drop]);
  const api = useMemo<ToastApi>(() => ({ ok: (t) => push("ok", t), bad: (t) => push("bad", t), info: (t) => push("info", t) }), [push]);
  return (
    <ToastCtx.Provider value={api}>
      {children}
      {createPortal(
        <div className="toasts" role="region" aria-label="Notifications" aria-live="polite">
          {items.map((t) => (
            <div key={t.id} className={`toast ${t.kind}`} role={t.kind === "bad" ? "alert" : "status"}>
              <span className="tmark" aria-hidden="true">{MARK[t.kind]}</span>
              <span className="ttext">{t.text}</span>
              <button className="tclose" aria-label="Dismiss" onClick={() => drop(t.id)}>✕</button>
            </div>
          ))}
        </div>, document.body)}
    </ToastCtx.Provider>
  );
}

/** Drop-in for `{ok && <div className="okbox">{ok}</div>}`: shows the text as a toast whenever it changes. */
export function OkToast({ text }: { text?: string }) {
  const t = useToast();
  useEffect(() => { if (text) t.ok(text); }, [text, t]);
  return null;
}

/* --------------------------------------------------------------- dialogs */
interface Base { title: string; body?: ReactNode; confirmText?: string; cancelText?: string; tone?: "primary" | "danger"; }
export interface ConfirmOpts extends Base { }
export interface PromptOpts extends Base { label?: string; type?: string; initial?: string; placeholder?: string; required?: boolean; }
export interface ChooseOpts extends Base { options: { value: string; label: string; hint?: string }[]; }
export interface ShowOpts { title: string; body: ReactNode; closeText?: string; wide?: boolean; }
export interface DialogApi {
  confirm: (o: ConfirmOpts) => Promise<boolean>;
  prompt: (o: PromptOpts) => Promise<string | null>;
  choose: (o: ChooseOpts) => Promise<string | null>;
  show: (o: ShowOpts) => Promise<void>;
}
const DlgCtx = createContext<DialogApi>({ confirm: async () => false, prompt: async () => null, choose: async () => null, show: async () => undefined });
export const useDialog = () => useContext(DlgCtx);

type Cur =
  | { kind: "confirm"; o: ConfirmOpts; done: (v: boolean) => void }
  | { kind: "prompt"; o: PromptOpts; done: (v: string | null) => void }
  | { kind: "choose"; o: ChooseOpts; done: (v: string | null) => void }
  | { kind: "show"; o: ShowOpts; done: () => void };

function DialogView({ cur, close }: { cur: Cur; close: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [text, setText] = useState(cur.kind === "prompt" ? cur.o.initial ?? "" : "");
  const [pick, setPick] = useState<string>("");
  const o = cur.o as Base & Partial<ShowOpts>;
  const needs = cur.kind === "prompt" ? !!cur.o.required && !text.trim() : cur.kind === "choose" ? !pick : false;

  const cancel = useCallback(() => { if (cur.kind === "confirm") cur.done(false); else if (cur.kind === "show") cur.done(); else cur.done(null); close(); }, [cur, close]);
  const ok = useCallback(() => {
    if (needs) return;
    if (cur.kind === "confirm") cur.done(true); else if (cur.kind === "show") cur.done();
    else if (cur.kind === "prompt") cur.done(text.trim()); else cur.done(pick);
    close();
  }, [cur, close, needs, text, pick]);

  // Focus goes into the dialog and comes back to where it was; Tab stays inside; Esc cancels.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const el = ref.current!;
    (el.querySelector<HTMLElement>("input, [data-autofocus]") || el.querySelector<HTMLElement>("button.primary, button.danger") || el)?.focus();
    return () => { before?.focus?.(); };
  }, []);
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); cancel(); }
    else if (e.key === "Enter" && !(e.target instanceof HTMLButtonElement) && !(e.target instanceof HTMLTextAreaElement)) { e.preventDefault(); ok(); }
    else if (e.key === "Tab") {
      const f = Array.from(ref.current!.querySelectorAll<HTMLElement>("button:not(:disabled), input, [href], select, textarea, [tabindex]:not([tabindex='-1'])")).filter((x) => x.offsetParent !== null);
      if (!f.length) return;
      const first = f[0]!, last = f[f.length - 1]!;
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  };
  const tone = cur.kind === "show" ? "primary" : (o.tone || "primary");
  const id = "dlg-title";
  return (
    <div className="dlg-back" onMouseDown={(e) => { if (e.target === e.currentTarget) cancel(); }}>
      <div ref={ref} className={`dlg${cur.kind === "show" && cur.o.wide ? " wide" : ""}`} role={tone === "danger" ? "alertdialog" : "dialog"} aria-modal="true" aria-labelledby={id} tabIndex={-1} onKeyDown={onKey}>
        <h3 id={id}>{o.title}</h3>
        {o.body && <div className="dlg-body">{o.body}</div>}
        {cur.kind === "prompt" && (
          <label className="dlg-field">{cur.o.label}
            <input type={cur.o.type || "text"} value={text} placeholder={cur.o.placeholder} onChange={(e) => setText(e.target.value)} />
          </label>
        )}
        {cur.kind === "choose" && (
          <div className="dlg-choices" role="radiogroup">
            {cur.o.options.map((x) => (
              <label key={x.value} className={`dlg-choice${pick === x.value ? " on" : ""}`}>
                <input type="radio" name="dlgchoice" checked={pick === x.value} onChange={() => setPick(x.value)} />
                <span><b>{x.label}</b>{x.hint && <span className="muted small"><br />{x.hint}</span>}</span>
              </label>
            ))}
          </div>
        )}
        <div className="dlg-actions">
          {cur.kind !== "show" && <button onClick={cancel}>{o.cancelText || "Cancel"}</button>}
          <button className={tone === "danger" ? "primary danger" : "primary"} data-autofocus={cur.kind === "show" ? "" : undefined} disabled={needs} onClick={ok}>{cur.kind === "show" ? (cur.o.closeText || "Close") : (o.confirmText || (cur.kind === "confirm" ? "Confirm" : "OK"))}</button>
        </div>
      </div>
    </div>
  );
}

function DialogProvider({ children }: { children: ReactNode }) {
  const [cur, setCur] = useState<Cur | null>(null);
  const [seq, setSeq] = useState(0);
  const open = useCallback((c: Cur) => { setSeq((n) => n + 1); setCur(c); }, []);
  const api = useMemo<DialogApi>(() => ({
    confirm: (o) => new Promise((res) => open({ kind: "confirm", o, done: res })),
    prompt: (o) => new Promise((res) => open({ kind: "prompt", o, done: res })),
    choose: (o) => new Promise((res) => open({ kind: "choose", o, done: res })),
    show: (o) => new Promise<void>((res) => open({ kind: "show", o, done: () => res() })),
  }), [open]);
  return (
    <DlgCtx.Provider value={api}>
      {children}
      {cur && createPortal(<DialogView key={seq} cur={cur} close={() => setCur(null)} />, document.body)}
    </DlgCtx.Provider>
  );
}

/** One wrapper for both. */
export function FeedbackProvider({ children }: { children: ReactNode }) {
  return <ToastProvider><DialogProvider>{children}</DialogProvider></ToastProvider>;
}
