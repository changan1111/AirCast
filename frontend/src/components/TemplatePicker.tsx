import { useCallback, useEffect, useState } from "react";
import { api, ApiError, PLATFORM_NAME, TextTemplate } from "../api";
import { Modal } from "./ClipModal";
import { useDialog, useToast } from "./Feedback";

const PLAT: Record<string, string> = { any: "Any platform", ...PLATFORM_NAME };

/** Add a template's text to the end of what is already written. Nothing is added twice. */
export function addText(current: string, tpl: string, kind: "title" | "description"): string {
  const have = current.replace(/\s+$/, "");
  if (!have) return tpl;
  if (have.includes(tpl.trim())) return current;
  return have + (kind === "title" ? " " : "\n\n") + tpl;
}

/** Saved texts (hashtags, sign-off lines) as one-click buttons. Works the same for Tamil or any other language. */
export default function TemplatePicker({ kind, platform, onInsert, disabled, current }: {
  kind: "title" | "description"; platform?: string; onInsert: (text: string) => void; disabled?: boolean; current?: string;
}) {
  const toast = useToast();
  const [items, setItems] = useState<TextTemplate[] | null>(null);
  const [manage, setManage] = useState(false);
  const load = useCallback(() => { api<{ items: TextTemplate[] }>("GET", "/api/templates").then((d) => setItems(d.items)).catch(() => setItems([])); }, []);
  useEffect(() => { load(); }, [load]);

  const shown = (items || []).filter((t) => t.kind === kind && (!platform || t.platform === "any" || t.platform === platform));
  const use = (t: TextTemplate) => {
    if (current !== undefined && current.includes(t.body.trim())) { toast.info(`“${t.name}” is already there.`); return; }
    onInsert(t.body);
  };
  return (
    <div className="tplbar">
      <span className="muted small">{kind === "title" ? "Title" : "Description"} templates:</span>
      {items && !shown.length && <span className="muted small">none saved{platform ? ` for ${PLAT[platform]}` : ""} yet</span>}
      {shown.map((t) => (
        <button key={t.id} type="button" className="tplchip" disabled={disabled} title={t.body} onClick={() => use(t)}>
          + {t.name}{!platform && t.platform !== "any" && <span className="tplplat"> {PLAT[t.platform]}</span>}
        </button>
      ))}
      <button type="button" className="tplmanage" onClick={() => setManage(true)}>Manage templates…</button>
      {manage && <TemplateManager onClose={() => { setManage(false); load(); }} />}
    </div>
  );
}

/** Add, change and delete the saved texts. */
function TemplateManager({ onClose }: { onClose: () => void }) {
  const dlg = useDialog();
  const toast = useToast();
  const [items, setItems] = useState<TextTemplate[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [name, setName] = useState(""), [platform, setPlatform] = useState<TextTemplate["platform"]>("any"), [kind, setKind] = useState<TextTemplate["kind"]>("description"), [body, setBody] = useState("");
  const [err, setErr] = useState("");
  const load = useCallback(() => { api<{ items: TextTemplate[] }>("GET", "/api/templates").then((d) => setItems(d.items)).catch((e) => setErr(e.message)); }, []);
  useEffect(() => { load(); }, [load]);

  const clear = () => { setEditing(null); setName(""); setPlatform("any"); setKind("description"); setBody(""); setErr(""); };
  const edit = (t: TextTemplate) => { setEditing(t.id); setName(t.name); setPlatform(t.platform); setKind(t.kind); setBody(t.body); setErr(""); };
  const save = async () => {
    setErr("");
    try {
      const payload = { name, platform, kind, body };
      if (editing) await api("PATCH", `/api/templates/${editing}`, payload); else await api("POST", "/api/templates", payload);
      toast.ok(editing ? "Template saved." : "Template added."); clear(); load();
    } catch (e) { setErr((e as ApiError).message); }
  };
  const del = async (t: TextTemplate) => {
    if (!(await dlg.confirm({ title: "Delete this template?", body: `“${t.name}” will be removed for everybody. Clips that already use its text are not changed.`, confirmText: "Delete", tone: "danger" }))) return;
    try { await api("DELETE", `/api/templates/${t.id}`); if (editing === t.id) clear(); load(); } catch (e) { setErr((e as ApiError).message); }
  };
  const limit = kind === "title" ? 300 : 5000;
  return (
    <Modal title="Title and description templates" sub="Saved text you add with one click: hashtags, channel sign-off lines, standard notes. Tamil and any other language work the same." onClose={onClose} foot={<><span style={{ flex: 1 }} /><button onClick={onClose}>Done</button></>}>
      {err && <div className="error" role="alert">{err}</div>}
      <div className="tplform">
        <h4 className="mdl-h">{editing ? "Change template" : "New template"}</h4>
        <div className="tplrow">
          <label>Name<input value={name} maxLength={80} placeholder="e.g. YouTube sign-off" onChange={(e) => setName(e.target.value)} /></label>
          <label>For<select value={platform} onChange={(e) => setPlatform(e.target.value as TextTemplate["platform"])}>{Object.entries(PLAT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>Goes into<select value={kind} onChange={(e) => setKind(e.target.value as TextTemplate["kind"])}><option value="description">Description</option><option value="title">Title</option></select></label>
        </div>
        <label>Text <span className={`counter ${[...body].length > limit ? "over" : ""}`}>{[...body].length}/{limit}</span>
          <textarea className="tplbody" rows={4} value={body} placeholder={"#AirCast #News\nSubscribe to our channel"} onChange={(e) => setBody(e.target.value)} /></label>
        <div className="btnrow">
          <button className="primary" disabled={!name.trim() || !body.trim() || [...body].length > limit} onClick={save}>{editing ? "Save changes" : "Add template"}</button>
          {editing && <button onClick={clear}>Cancel</button>}
        </div>
      </div>
      <h4 className="mdl-h" style={{ marginTop: 18 }}>Saved templates</h4>
      {!items.length && <div className="muted">No templates yet. Add the first one above.</div>}
      {items.length > 0 && (
        <div className="tablewrap"><table className="grid">
          <thead><tr><th scope="col">Name</th><th scope="col">For</th><th scope="col">Into</th><th scope="col">Text</th><th scope="col"></th></tr></thead>
          <tbody>{items.map((t) => (
            <tr key={t.id}>
              <td>{t.name}{t.created_by_name && <div className="muted small">by {t.created_by_name}</div>}</td>
              <td className="nw">{PLAT[t.platform]}</td><td>{t.kind === "title" ? "Title" : "Description"}</td>
              <td><div className="tplbody tplpreview">{t.body}</div></td>
              <td className="actions">{t.can_edit ? <><button onClick={() => edit(t)}>Edit</button> <button onClick={() => del(t)}>Delete</button></> : <span className="muted small">view only</span>}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </Modal>
  );
}
