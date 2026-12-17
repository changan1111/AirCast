// Integer-frame timecode maths (mirror of backend app/media/timecode.py; same test vectors).
export interface Fps { num: number; den: number }

export const fpsValue = (f: Fps) => f.num / f.den;
export const nominal = (f: Fps) => Math.round(f.num / f.den);
export const dropCapable = (f: Fps) => f.den === 1001 && (f.num === 30000 || f.num === 60000);

export function framesPerDay(f: Fps, drop: boolean): number {
  const nom = nominal(f);
  let base = nom * 86400;
  if (drop && dropCapable(f)) base -= (nom / 15) * (1440 - 144);
  return base;
}

/** Frames since 00:00:00:00 -> "HH:MM:SS:FF" (";" before FF for drop-frame). Wraps at 24 h. */
export function framesToTc(n: number, f: Fps, drop: boolean): string {
  const nom = nominal(f);
  n = Math.floor(n);
  const day = framesPerDay(f, drop);
  n = ((n % day) + day) % day;
  const useDrop = drop && dropCapable(f);
  if (useDrop) {
    const d = nom / 15;
    const per10 = nom * 600 - d * 9;
    const perMin = nom * 60 - d;
    const big = Math.floor(n / per10);
    const rem = n % per10;
    n += d * 9 * big + (rem >= d ? d * Math.floor((rem - d) / perMin) : 0);
  }
  const ff = n % nom;
  const ss = Math.floor(n / nom) % 60;
  const mm = Math.floor(n / (nom * 60)) % 60;
  const hh = Math.floor(n / (nom * 3600)) % 24;
  const p = (x: number) => String(x).padStart(2, "0");
  return `${p(hh)}:${p(mm)}:${p(ss)}${useDrop ? ";" : ":"}${p(ff)}`;
}

const TC_RE = /^\s*(\d{1,2}):(\d{2}):(\d{2})[:;.,](\d{2,3})\s*$/;

/** "HH:MM:SS:FF" -> frames since 00:00:00:00 of that day, or null if invalid. */
export function tcToFrames(tc: string, f: Fps, drop: boolean): number | null {
  const m = TC_RE.exec(tc);
  if (!m) return null;
  const [h, mi, s, fr] = [+m[1], +m[2], +m[3], +m[4]];
  const nom = nominal(f);
  if (mi > 59 || s > 59 || fr >= nom || h > 23) return null;
  const useDrop = drop && dropCapable(f);
  if (useDrop) {
    const d = nom / 15;
    if (s === 0 && mi % 10 !== 0 && fr < d) return null; // dropped label does not exist
    const totalMin = 60 * h + mi;
    return (h * 3600 + mi * 60 + s) * nom + fr - d * (totalMin - Math.floor(totalMin / 10));
  }
  return (h * 3600 + mi * 60 + s) * nom + fr;
}

/** Place a typed timecode on the timeline's absolute (unwrapped) frame axis. */
export function tcToAbsolute(tc: string, f: Fps, drop: boolean, start: number, end: number): number | null {
  const base = tcToFrames(tc, f, drop);
  if (base === null) return null;
  const day = framesPerDay(f, drop);
  const k0 = Math.floor((start - base) / day);
  for (let k = k0; k <= k0 + 2; k++) {
    const a = base + k * day;
    if (a >= start && a < end) return a;
  }
  return null;
}

export const framesToSeconds = (n: number, f: Fps) => (n * f.den) / f.num;

export function fmtDuration(frames: number, f: Fps): string {
  const s = framesToSeconds(frames, f);
  const m = Math.floor(s / 60);
  return `${m}:${(s - m * 60).toFixed(2).padStart(5, "0")}  (${frames} frames)`;
}
