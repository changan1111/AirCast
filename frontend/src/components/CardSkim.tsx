import { useEffect, useRef, useState } from "react";
import { api } from "../api";

/* Hover preview: rest the pointer on a card, then move left to right to scrub through the recording. */
export default function CardSkim({ id }: { id: number }) {
  const box = useRef<HTMLDivElement>(null), video = useRef<HTMLVideoElement>(null);
  const [on, setOn] = useState(false), [ready, setReady] = useState(false), [shown, setShown] = useState(false);
  useEffect(() => {
    const card = box.current?.closest(".thumbcard");
    if (!card) return;
    let timer = 0;
    // a short wait, so sweeping across the grid starts nothing on the server
    const enter = () => { timer = window.setTimeout(() => setOn(true), 700); };
    const leave = () => { window.clearTimeout(timer); setOn(false); setShown(false); setReady(false); };
    card.addEventListener("mouseenter", enter); card.addEventListener("mouseleave", leave);
    return () => { window.clearTimeout(timer); card.removeEventListener("mouseenter", enter); card.removeEventListener("mouseleave", leave); };
  }, []);
  useEffect(() => {
    if (!on) return;
    let stop = false;
    api<{ status: string }>("GET", `/api/recordings/${id}/skim`).then((r) => { if (!stop) setReady(r.status === "ready"); }).catch(() => {});
    return () => { stop = true; };
  }, [on, id]);
  return (
    <div className="cardskim" ref={box} aria-hidden="true" onMouseMove={(e) => {
      const v = video.current;
      if (!v || !v.duration) return;
      const r = e.currentTarget.getBoundingClientRect();
      v.currentTime = Math.min(v.duration - 0.05, Math.max(0, ((e.clientX - r.left) / r.width) * v.duration));
    }}>
      {on && ready && <video ref={video} src={`/api/recordings/${id}/skim/video`} muted playsInline preload="auto" onSeeked={() => setShown(true)} style={{ opacity: shown ? 1 : 0 }} />}
    </div>
  );
}
