import { useCallback, useEffect, useState } from "react";
import { api, Piece, StagedPieces } from "../api";
import { mergeMessage, mergeStaged } from "../mpvPieces";
import { fmtDuration } from "../timecode";

const fpsOf = (s: string) => { const [n, d] = s.split("/").map(Number); return { num: n || 25, den: d || 1 }; };

interface Props {
  recId: number;
  pieces: Piece[];                          // the editor's own piece list
  setPieces: (p: Piece[]) => void;
  reserved: number;                         // places taken by the current In/Out marks (added automatically at export)
  onDone: (text: string) => void;
}

/** "Pieces from mpv (N)": ranges the editor marked in mpv and sent for this recording. Nothing joins the clip until a button is pressed. */
export default function MpvStaged({ recId, pieces, setPieces, reserved, onDone }: Props) {
  const [st, setSt] = useState<StagedPieces | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setSt(await api<StagedPieces>("GET", `/api/recordings/${recId}/pieces`)); } catch { /* the recording is not ready yet, or this person cannot edit: nothing to show */ }
  }, [recId]);

  useEffect(() => { setNote(""); setSt(null); }, [recId]);
  useEffect(() => {
    load();
    const onVis = () => { if (document.visibilityState === "visible") load(); };
    window.addEventListener("focus", load);
    document.addEventListener("visibilitychange", onVis);
    const iv = window.setInterval(load, 15000);          // back from mpv to this tab: the pieces appear by themselves
    return () => { window.removeEventListener("focus", load); document.removeEventListener("visibilitychange", onVis); window.clearInterval(iv); };
  }, [load]);

  const apply = async (mode: "add" | "replace") => {
    if (!st) return;
    const r = mergeStaged(pieces, st.items, st.max_pieces, reserved, mode);
    setBusy(true);
    try {
      const handled = [...r.added, ...r.duplicates].map((s) => s.id);       // those that did not fit stay waiting in AirCast
      if (handled.length) await api("DELETE", `/api/recordings/${recId}/pieces?ids=${handled.join(",")}`);
      setPieces(r.list);
      const text = mergeMessage(r, st.max_pieces);
      setNote(r.left.length ? text : "");
      onDone(text);
      await load();
    } catch (e: any) { setNote(e.message || "could not add the pieces"); } finally { setBusy(false); }
  };

  const discard = async () => {
    setBusy(true);
    try { await api("DELETE", `/api/recordings/${recId}/pieces`); setNote(""); await load(); }
    catch (e: any) { setNote(e.message || "could not discard the pieces"); } finally { setBusy(false); }
  };

  if (!st || (!st.items.length && !st.stale)) return note ? <div className="warnbox" role="status">{note}</div> : null;
  return (
    <div className="okbox" role="status" aria-live="polite" data-tour="mpv-pieces">
      {st.items.length > 0 && <>
        <b>Pieces from mpv ({st.items.length})</b>{" "}
        <span className="muted small">sent from your mpv player for this recording. Nothing joins your clip until you choose.</span>
        {st.items.map((p) => (
          <div key={p.id} className="piece">
            <span><span className="muted small">{p.position}.</span> <span className="mono small">{p.in_tc} → {p.out_tc}</span>{" "}
              <span className="muted small">· {fmtDuration(p.n_frames, fpsOf(p.fps))}</span></span>
          </div>
        ))}
        <div className="btnrow" style={{ marginTop: 8 }}>
          <button className="primary" disabled={busy} onClick={() => apply("add")}>Add to my clip</button>
          <button disabled={busy} onClick={() => apply("replace")} title="Remove the pieces in your list and use these instead">Replace my pieces</button>
          <button className="ghost" disabled={busy} onClick={discard}>Discard</button>
        </div>
      </>}
      {st.stale > 0 && (
        <div className="warnbox">{st.stale} piece{st.stale > 1 ? "s" : ""} from mpv {st.stale > 1 ? "were" : "was"} dropped because the recording file changed after you sent {st.stale > 1 ? "them" : "it"}. Send again from mpv.{" "}
          {!st.items.length && <button disabled={busy} onClick={discard}>Dismiss</button>}</div>
      )}
      {note && <div className="warnbox" role="alert">{note}</div>}
    </div>
  );
}
