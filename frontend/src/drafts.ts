// Unfinished editor work (marks, layout, text, bottom clip ...) is kept per recording in this browser tab (sessionStorage).
// The editor writes it; the header, the recordings list and the editor's own banner read it through these helpers.
export const draftKey = (id: string | number | undefined) => `aircast.draft.${id}`;
const PREFIX = "aircast.draft.";

export interface DraftInfo { id: string; filename: string; savedAt: number; inF: number | null; outF: number | null; hasMarks: boolean }

const hasMarks = (d: any) => d.inF != null || d.outF != null || (d.clipB && (d.clipB.inF != null || d.clipB.outF != null));

/** Every recording that has work in progress (marks set), newest first. */
export function listDrafts(): DraftInfo[] {
  const out: DraftInfo[] = [];
  try {
    for (let i = 0; i < sessionStorage.length; i++) {
      const k = sessionStorage.key(i);
      if (!k || !k.startsWith(PREFIX)) continue;
      const d = JSON.parse(sessionStorage.getItem(k) || "null");
      if (d && typeof d === "object" && hasMarks(d)) out.push({ id: k.slice(PREFIX.length), filename: d.filename || `recording ${k.slice(PREFIX.length)}`, savedAt: Number(d.savedAt) || 0, inF: d.inF ?? null, outF: d.outF ?? null, hasMarks: true });
    }
  } catch { /* storage unavailable: nothing to list */ }
  return out.sort((a, b) => b.savedAt - a.savedAt);
}

export const clearDraft = (id: string | number | undefined) => { try { sessionStorage.removeItem(draftKey(id)); } catch { /* ignore */ } };
