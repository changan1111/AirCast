import { describe, expect, it } from "vitest";
import { framesToTc, tcToAbsolute, tcToFrames } from "./timecode";

const F2997 = { num: 30000, den: 1001 };
const F25 = { num: 25, den: 1 };

describe("timecode (same vectors as the Python backend)", () => {
  it("drop-frame vectors", () => {
    expect(tcToFrames("00:01:00;02", F2997, true)).toBe(1800);
    expect(tcToFrames("00:00:59;29", F2997, true)).toBe(1799);
    expect(tcToFrames("00:10:00;00", F2997, true)).toBe(17982);
    expect(tcToFrames("01:00:00;00", F2997, true)).toBe(107892);
    expect(framesToTc(1800, F2997, true)).toBe("00:01:00;02");
    expect(framesToTc(17982, F2997, true)).toBe("00:10:00;00");
  });
  it("non-drop vectors", () => {
    expect(tcToFrames("10:00:00:00", F25, false)).toBe(900000);
    expect(tcToFrames("01:00:00:00", { num: 30, den: 1 }, false)).toBe(108000);
  });
  it("round trip", () => {
    for (let n = 0; n < 220000; n += 1) {
      if (tcToFrames(framesToTc(n, F2997, true), F2997, true) !== n) throw new Error("drop-frame round trip failed at " + n);
    }
  });
  it("rejects invalid labels", () => {
    expect(tcToFrames("00:01:00;00", F2997, true)).toBeNull();
    expect(tcToFrames("00:00:00:25", F25, false)).toBeNull();
    expect(tcToFrames("garbage", F25, false)).toBeNull();
  });
  it("places typed timecode on the unwrapped axis (midnight rollover)", () => {
    const day = 25 * 86400;
    const start = day - 100;
    const end = day + 400;
    expect(tcToAbsolute("00:00:00:05", F25, false, start, end)).toBe(day + 5);
    expect(tcToAbsolute("23:59:59:20", F25, false, start, end)).toBe(day - 5);
    expect(tcToAbsolute("12:00:00:00", F25, false, start, end)).toBeNull();
  });
});
