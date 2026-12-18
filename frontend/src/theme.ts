import { useCallback, useEffect, useState } from "react";

export type Theme = "light" | "dark";
const KEY = "aircast.theme";

export function systemTheme(): Theme { try { return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; } catch { return "light"; } }
export function currentTheme(): Theme { try { const s = localStorage.getItem(KEY); if (s === "light" || s === "dark") return s; } catch { /* ignore */ } return systemTheme(); }
export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t === "dark" ? "#0b1220" : "#f3f6fb");
}

/** [theme, toggle]. Follows the computer's setting until the person picks one with the toggle. */
export function useTheme(): [Theme, () => void] {
  const [t, setT] = useState<Theme>(currentTheme);
  useEffect(() => { applyTheme(t); }, [t]);
  const toggle = useCallback(() => setT((p) => { const n: Theme = p === "dark" ? "light" : "dark"; try { localStorage.setItem(KEY, n); } catch { /* ignore */ } return n; }), []);
  return [t, toggle];
}
