import { useCallback, useEffect, useState } from "react";
import { api, fmtDate, MpvToken } from "../api";
import PageHead from "../components/PageHead";

/** My mpv token: the key that lets the AirCast script inside mpv send In/Out pieces for me. Shown once, never stored in clear. */
export default function MpvTokenPage() {
  const [items, setItems] = useState<MpvToken[]>([]);
  const [label, setLabel] = useState("");
  const [fresh, setFresh] = useState<{ token: string; label: string } | null>(null);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try { setItems((await api<{ items: MpvToken[] }>("GET", "/api/mpv/tokens")).items); } catch (e: any) { setErr(e.message); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const make = async () => {
    setErr(""); setCopied(false);
    try {
      const r = await api<{ token: string; label: string }>("POST", "/api/mpv/tokens", { label });
      setFresh({ token: r.token, label: r.label }); setLabel(""); await load();
    } catch (e: any) { setErr(e.message); }
  };
  const revoke = async (t: MpvToken) => {
    if (!window.confirm(`Revoke the token “${t.label || "no name"}”? The mpv on that PC stops working until you give it a new one.`)) return;
    try { await api("DELETE", `/api/mpv/tokens/${t.id}`); await load(); } catch (e: any) { setErr(e.message); }
  };
  const lines = fresh ? `server=${window.location.origin}\ntoken=${fresh.token}` : "";
  const copy = async () => {
    try { await navigator.clipboard.writeText(lines); setCopied(true); } catch { setCopied(false); }       // plain http has no clipboard API: the box below can be selected by hand
  };

  return (
    <div>
      <PageHead title="My mpv token" sub="Lets the AirCast script in your mpv player send the In/Out pieces you mark to this account." />
      {err && <div className="error" role="alert">{err}</div>}
      <div className="pieces">
        <b>Make a token</b>
        <p className="muted small">Make one per PC. It never expires; revoke it here when a PC is no longer used. It is shown once.</p>
        <div style={{ display: "flex", gap: 8 }}>
          <input value={label} maxLength={80} placeholder="Name, for example Newsroom PC 3" onChange={(e) => setLabel(e.target.value)} onKeyDown={(e) => e.key === "Enter" && make()} aria-label="Token name" />
          <button className="primary" onClick={make}>Make a token</button>
        </div>
        {fresh && (
          <div className="okbox" role="status">
            <b>Copy this now. It is not shown again.</b>
            <p className="small">Put these two lines in <span className="mono">aircast.conf</span> (the installer asks for them):</p>
            <textarea className="mono" readOnly rows={2} style={{ width: "100%" }} value={lines} onFocus={(e) => e.currentTarget.select()} aria-label="Token lines" />
            <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>
          </div>
        )}
      </div>
      <table className="grid" style={{ marginTop: 14 }}>
        <thead><tr><th scope="col">Name</th><th scope="col">Made</th><th scope="col">Last used</th><th scope="col">Status</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {items.length === 0 && <tr><td colSpan={5} className="muted">No tokens yet.</td></tr>}
          {items.map((t) => (
            <tr key={t.id}>
              <td>{t.label || <span className="muted">no name</span>}</td>
              <td>{fmtDate(t.created_at)}</td>
              <td>{t.last_used_at ? fmtDate(t.last_used_at) : <span className="muted">never</span>}</td>
              <td>{t.revoked_at ? <span className="muted">revoked</span> : "active"}</td>
              <td>{!t.revoked_at && <button onClick={() => revoke(t)}>Revoke</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="pieces">
        <b>Set up a PC (once)</b>
        <ol className="small">
          <li>Install mpv (Windows: mpv.io &gt; Installation. Mac: <span className="mono">brew install mpv</span>).</li>
          <li>Run the installer from the AirCast <span className="mono">mpv</span> folder: <span className="mono">install_windows.ps1</span> (right-click &gt; Run with PowerShell) or <span className="mono">bash install_mac.sh</span>. Give it the address <span className="mono">{window.location.origin}</span>, the NAS folder on that PC and the token above.</li>
          <li>Open a recording with “Open in mpv” in the clip editor. Pause on the first frame and press <b>i</b>, on the last frame and press <b>o</b>, then <b>a</b> to keep the piece. When all are marked press <b>Ctrl+s</b> to send them.</li>
          <li>Come back to the clip editor: the pieces appear at the top. Choose “Add to my clip”.</li>
        </ol>
      </div>
    </div>
  );
}
