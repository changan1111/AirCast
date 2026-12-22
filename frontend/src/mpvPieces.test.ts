import { describe, expect, it } from "vitest";
import type { Piece, StagedPiece } from "./api";
import { mergeMessage, mergeStaged, mpvCommand, mpvUrl, startSeconds } from "./mpvPieces";

const P = (rid: number, a: number, b: number): Piece => ({ recording_id: rid, filename: `r${rid}.mxf`, in_frame: a, out_frame: b, n_frames: b - a, in_tc: "", out_tc: "", fps: "25/1" });
const S = (id: number, rid: number, a: number, b: number): StagedPiece => ({ ...P(rid, a, b), id, position: id, source: "mpv", length_s: (b - a) / 25, file_in_frame: a, file_out_frame: b });

describe("staged mpv pieces join the clip", () => {
  it("add: appended in order after the pieces already there, exactly the frames the server stored", () => {
    const r = mergeStaged([P(1, 0, 10)], [S(1, 1, 20, 30), S(2, 2, 5, 9)], 20, 0, "add");
    expect(r.list.map((p) => [p.recording_id, p.in_frame, p.out_frame])).toEqual([[1, 0, 10], [1, 20, 30], [2, 5, 9]]);
    expect(r.added.map((s) => s.id)).toEqual([1, 2]);
    expect("id" in r.list[1]).toBe(false);                     // only editor Piece fields are kept
  });
  it("add: a piece already in the list is skipped (and reported), not doubled", () => {
    const r = mergeStaged([P(1, 20, 30)], [S(1, 1, 20, 30), S(2, 1, 40, 50), S(3, 1, 40, 50)], 20, 0, "add");
    expect(r.list.map((p) => p.in_frame)).toEqual([20, 40]);
    expect(r.duplicates.map((s) => s.id)).toEqual([1, 3]);
  });
  it("replace: the old pieces go, the staged ones come", () => {
    const r = mergeStaged([P(9, 0, 5), P(9, 6, 8)], [S(1, 1, 20, 30)], 20, 0, "replace");
    expect(r.list.map((p) => p.recording_id)).toEqual([1]);
  });
  it("the limit: adds up to 20 and the rest stay waiting", () => {
    const current = Array.from({ length: 18 }, (_, i) => P(1, i * 10, i * 10 + 5));
    const staged = [S(1, 2, 0, 5), S(2, 2, 10, 15), S(3, 2, 20, 25), S(4, 2, 30, 35)];
    const r = mergeStaged(current, staged, 20, 0, "add");
    expect(r.list.length).toBe(20);
    expect(r.added.map((s) => s.id)).toEqual([1, 2]);
    expect(r.left.map((s) => s.id)).toEqual([3, 4]);
    expect(mergeMessage(r, 20)).toContain("at most, so 2 are still waiting in AirCast");
  });
  it("the current In/Out marks take one place (they are added automatically at export)", () => {
    const current = Array.from({ length: 18 }, (_, i) => P(1, i * 10, i * 10 + 5));
    const r = mergeStaged(current, [S(1, 2, 0, 5), S(2, 2, 10, 15)], 20, 1, "add");
    expect(r.list.length).toBe(19);
    expect(r.left.map((s) => s.id)).toEqual([2]);
  });
  it("replace also respects the limit", () => {
    const staged = Array.from({ length: 25 }, (_, i) => S(i + 1, 1, i * 10, i * 10 + 5));
    const r = mergeStaged([], staged, 20, 0, "replace");
    expect(r.list.length).toBe(20);
    expect(r.left.length).toBe(5);
  });
  it("nothing staged changes nothing", () => {
    const cur = [P(1, 0, 10)];
    const r = mergeStaged(cur, [], 20, 0, "add");
    expect(r.list).toEqual(cur);
    expect(mergeMessage(r, 20)).toBe("Added 0 pieces from mpv to your clip.");
  });
});

describe("Open in mpv", () => {
  it("starts a hair before the playhead frame, never after it", () => {
    expect(startSeconds(0, 25)).toBe(0);
    for (const [frame, fps] of [[312, 25], [1000, 30000 / 1001], [89999, 25], [77, 50]] as const) {
      const t = frame / fps, s = startSeconds(frame, fps);
      expect(s).toBeLessThan(t);
      expect(t - s).toBeLessThan(0.0016);                     // far less than one frame (at most 1.5 ms)
    }
  });
  it("link: only the path inside the NAS folder travels, encoded", () => {
    expect(mpvUrl("day 1/news a.mxf", 12.4795)).toBe("aircast-mpv://open?rel=day%201%2Fnews%20a.mxf&t=12.4795");
    expect(mpvUrl("a.mxf", 0)).toBe("aircast-mpv://open?rel=a.mxf&t=0");
  });
  it("command: the path as the PC sees it (Windows drive letter, Mac /Volumes)", () => {
    expect(mpvCommand("win", "Z:\\", "day 1/a.mxf", 12.4795)).toBe('mpv --pause --start=12.4795 "Z:\\day 1\\a.mxf"');
    expect(mpvCommand("win", "Z:", "a.mxf", 0)).toBe('mpv --pause --start=0 "Z:\\a.mxf"');
    expect(mpvCommand("mac", "/Volumes/INGEST/", "day 1/a.mxf", 3)).toBe('mpv --pause --start=3.0000 "/Volumes/INGEST/day 1/a.mxf"');
    expect(mpvCommand("mac", "/Volumes/INGEST", 'we"ird$.mxf', 0)).toBe('mpv --pause --start=0 "/Volumes/INGEST/we\\"ird\\$.mxf"');
  });
});
