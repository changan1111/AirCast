// Pieces sent from the editor's mpv player: how they join the clip, and how "Open in mpv" builds its link and command.
// Pure functions (no React, no network) so they can be tested alone. See backend app/routers/mpv.py for the other side.
import type { Piece, StagedPiece } from "./api";

/** The fields the editor's own piece list uses (the server adds id/position/source on top). */
export const toPiece = (s: StagedPiece): Piece => ({
  recording_id: s.recording_id, filename: s.filename, in_frame: s.in_frame, out_frame: s.out_frame,
  n_frames: s.n_frames, in_tc: s.in_tc, out_tc: s.out_tc, fps: s.fps,
});

const key = (p: { recording_id: number; in_frame: number; out_frame: number }) => `${p.recording_id}:${p.in_frame}:${p.out_frame}`;

export interface MergeResult {
  list: Piece[];                 // the new piece list
  added: StagedPiece[];          // staged pieces that went into the list
  duplicates: StagedPiece[];     // staged pieces that were already in the list (skipped)
  left: StagedPiece[];           // staged pieces that did not fit under the limit (they stay waiting in AirCast)
}

/**
 * Put staged mpv pieces into the clip, in order.
 *  mode "add": after the pieces already there, skipping any that are already in the list.
 *  mode "replace": instead of the pieces already there.
 * `max` is the most pieces one clip may have; `reserved` is how many places the current In/Out marks already take
 * (they are added automatically at export). Nothing beyond the limit is added: it is reported in `left`.
 */
export function mergeStaged(current: Piece[], staged: StagedPiece[], max: number, reserved: number, mode: "add" | "replace"): MergeResult {
  const base = mode === "add" ? current : [];
  const seen = new Set(base.map(key));
  const added: StagedPiece[] = [], duplicates: StagedPiece[] = [], left: StagedPiece[] = [];
  for (const s of staged) {
    if (seen.has(key(s))) { duplicates.push(s); continue; }
    if (base.length + added.length + reserved < max) { added.push(s); seen.add(key(s)); } else left.push(s);
  }
  return { list: [...base, ...added.map(toPiece)], added, duplicates, left };
}

/** The sentence that tells the editor what happened. */
export function mergeMessage(r: MergeResult, max: number): string {
  const n = r.added.length;
  const parts = [`Added ${n} piece${n === 1 ? "" : "s"} from mpv to your clip.`];
  if (r.duplicates.length) parts.push(`${r.duplicates.length} already in the list ${r.duplicates.length === 1 ? "was" : "were"} skipped.`);
  if (r.left.length) parts.push(`A clip can have ${max} pieces at most, so ${r.left.length} ${r.left.length === 1 ? "is" : "are"} still waiting in AirCast. Remove some pieces, then press Add again.`);
  return parts.join(" ");
}

/** Where mpv should start so that the first picture it shows is the playhead frame (a hair before it, never after). */
export function startSeconds(fileFrame: number, fps: number): number {
  if (!(fps > 0) || !(fileFrame > 0)) return 0;
  return Math.max(0, Math.floor((fileFrame / fps) * 1000) / 1000 - 0.0005);
}
const secText = (s: number) => (s === 0 ? "0" : s.toFixed(4));

/** The aircast-mpv:// link. It carries only the path inside the NAS folder; the helper on each PC adds that PC's own NAS folder. */
export const mpvUrl = (rel: string, secs: number) => `aircast-mpv://open?rel=${encodeURIComponent(rel)}&t=${secText(secs)}`;

export type PcOs = "win" | "mac";
export const detectOs = (): PcOs => (typeof navigator !== "undefined" && /win/i.test(navigator.platform || navigator.userAgent || "") ? "win" : "mac");
export const defaultNasRoot = (os: PcOs) => (os === "win" ? "\\\\NAS-NAME\\INGEST\\BASEBAND_INGEST" : "/Volumes/INGEST/BASEBAND_INGEST");

/** The command to type by hand, with the path as THIS PC sees it. */
export function mpvCommand(os: PcOs, nasRoot: string, rel: string, secs: number): string {
  const root = (nasRoot || defaultNasRoot(os)).replace(/[\\/]+$/, "");
  if (os === "win") return `mpv --pause --start=${secText(secs)} "${root}\\${rel.replace(/\//g, "\\")}"`;
  const shq = (x: string) => x.replace(/(["\\$`])/g, "\\$1");
  return `mpv --pause --start=${secText(secs)} "${shq(root + "/" + rel)}"`;
}
