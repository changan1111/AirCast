import { useEffect, useState } from "react";
import { api } from "../api";

type Marker = { id: number; tc: string; note: string; by_name: string };

export default function Markers({ id, currentTc, onUse }: { id: number; currentTc: () => Promise<string | null>; onUse: (which: "in" | "out", tc: string) => void }) {
  const [items, setItems] = useState<Marker[]>([]), [note, setNote] = useState(""), [err, setErr] = useState("");
  const load = () => api<{ items: Marker[] }>("GET", `/api/markers?recording_id=${id}`).then((d) => setItems(d.items)).catch((e) => setErr(e.message));
  useEffect(() => { load(); const iv = setInterval(load, 5000); return () => clearInterval(iv); }, [id]);
  const add = async () => {
    setErr("");
    try {
      const tc = await currentTc();
      if (!tc) { setErr("No timecode yet. Wait for the preview to start."); return; }
      await api("POST", "/api/markers", { recording_id: id, tc, note }); setNote(""); load();
    } catch (e: any) { setErr(e.message); }
  };
  const remove = (mid: number) => api("DELETE", `/api/markers/${mid}`).then(load).catch((e) => setErr(e.message));
  return (
    <div style={{ marginTop: 8 }}>
      <div className="btnrow"><input value={note} maxLength={200} placeholder="Note for this moment" onChange={(e) => setNote(e.target.value)} /><button onClick={add}>Add marker</button></div>
      {err && <div className="error" role="alert">{err}</div>}
      {items.map((m) => (
        <div key={m.id} className="btnrow">
          <span className="mono">{m.tc}</span><span style={{ flex: 1 }}>{m.note} <span className="muted small">{m.by_name}</span></span>
          <button onClick={() => onUse("in", m.tc)}>In</button><button onClick={() => onUse("out", m.tc)}>Out</button><button onClick={() => remove(m.id)}>Delete</button>
        </div>))}
    </div>
  );
}
