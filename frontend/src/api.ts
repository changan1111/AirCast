export type Role = "admin" | "editor" | "approver";
export const ALL_ROLES: Role[] = ["admin", "editor", "approver"];
export interface User { id: number; username: string; display_name: string; role: Role; roles: Role[]; must_change_password: boolean; approve_own?: boolean }
/** True if the user holds at least one of the given roles. */
export const hasRole = (u: { roles?: Role[]; role?: Role } | null | undefined, ...r: Role[]) =>
  !!u && r.some((x) => (u.roles ?? (u.role ? [u.role] : [])).includes(x));

let csrf = "";
export const setCsrf = (t: string) => { csrf = t; };
let onUnauthorized: () => void = () => {};
export const setUnauthorizedHandler = (f: () => void) => { onUnauthorized = f; };

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) { super(message); }
}

export async function api<T = any>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrf;
  const r = await fetch(url, { method, headers, credentials: "same-origin", body: body === undefined ? undefined : JSON.stringify(body) });
  if (r.status === 401 && !url.startsWith("/api/auth/")) onUnauthorized();
  if (!r.ok) {
    let msg = r.statusText, code: string | undefined;
    try {
      const j = await r.json();
      const d = j.detail;
      if (typeof d === "string") msg = d;
      else if (d && typeof d === "object" && !Array.isArray(d)) { msg = d.message || msg; code = d.code; }
      else if (Array.isArray(d)) msg = d.map((x: any) => x.msg).join("; ");
    } catch { /* ignore */ }
    throw new ApiError(r.status, msg, code);
  }
  return (r.status === 204 ? undefined : await r.json()) as T;
}

export async function upload<T = any>(url: string, form: FormData): Promise<T> {
  const r = await fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf }, credentials: "same-origin", body: form });
  if (r.status === 401) onUnauthorized();
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); const d = j.detail; msg = typeof d === "string" ? d : d?.message || (Array.isArray(d) ? d.map((x: any) => x.msg).join("; ") : msg); } catch { /* ignore */ }
    throw new ApiError(r.status, msg);
  }
  return (await r.json()) as T;
}

export interface BrandingTemplate { id: number; name: string; description: string | null; is_default: boolean; has_logo: boolean; intro: string[]; outro: string[]; lower_third: boolean; version: number }

export interface Recording {
  id: number; filename: string; series_key: string; size_bytes: number; recorded_at: string; state: string; state_reasons: string[];
  duration_s: number | null; fps_num: number | null; fps_den: number | null; n_frames: number | null; n_frames_source: string | null;
  width: number | null; height: number | null; codec: string | null; interlaced: boolean | null; start_tc: string | null;
  tc_drop: boolean | null; proxy_status: string; generation: number; rel_path: string; pinned?: boolean; folder?: string; full_path?: string; events?: { at: string; kind: string; detail: string }[];
}

export interface Chunk { recording_id: number; filename: string; start: number; end: number; n_frames: number; start_tc: string | null; generation: number; proxy_status: string; frames_exact: boolean; proxy_progress?: number | null; proxy_queued?: boolean; full_ready?: boolean; full_building?: boolean; windows?: { id: number; start: number; n: number }[]; windows_building?: boolean }
export interface Timeline {
  width: number; height: number; sar: string; display_aspect: number;
  fps_num: number; fps_den: number; tc_drop: boolean; has_timecode: boolean; start: number; end: number; frames_per_day: number;
  chunks: Chunk[]; warnings: { side: string; recording_id: number; message: string; gap_frames: number | null }[];
}

/** Stacked 9:16 layout: clip A on top, an explanation text row, clip B below. Band heights are % of the frame height. */
export interface TextLine { text: string; color: string; size: number }          // size is relative to the other lines (1 = normal)
export interface StackConfig {
  layout: "vertical" | "side";                       // vertical = 9:16 top / text row / bottom;  side = 16:9 clip(s) left + text pane right
  pane: "left" | "right"; left_pct: number; split_pct: number;               // side layout: width of the clip area, and (two clips) height of the top clip
  top_pct: number; text_pct: number; top_fit: "fit" | "fill"; top_x: number; top_y: number; top_inset: number;
  bottom_fit: "fit" | "fill"; bottom_x: number; bottom_y: number; bottom_inset: number;
  audio: "a" | "b" | "mix"; mix_b_gain: number; text: string; text_lines: TextLine[]; text_align: "left" | "center" | "right";
  text_color: string; bg_color: string; bg_color2: string | null;
}
export interface StackInfo extends StackConfig {
  clip_b: { recording_id: number; filename: string; in_frame: number; out_frame: number; n_frames: number; in_tc: string | null; out_tc: string | null; fps: string } | null;
  main_frames: number; a_frames: number; b_frames_at_out_rate: number;
}

export interface ExportRow {
  id: number; job_id: number; name: string | null; created_by: number; created_by_name: string; anchor_recording_id: number; preset: string;
  in_tc: string | null; out_tc: string | null; n_frames: number; duration_s: number; fps_num: number; fps_den: number;
  state: "queued" | "running" | "ready" | "failed" | "cancelled" | "expired"; progress: number | null; output_size: number | null;
  error: string | null; created_at: string; finished_at: string | null; validation: any; attempts: number | null; deduplicated?: boolean;
  source_kind?: "file" | "live"; provisional?: boolean; superseded_by?: number | null;
  pieces?: { recording_id: number; in_tc: string | null; out_tc: string | null; n_frames: number }[] | null;
  title: string | null; description: string | null; crop_pos: number; review_state: "draft" | "submitted" | "approved" | "rejected";
  review_note: string | null; submitted_by_name: string | null; reviewed_by_name: string | null; submitted_at: string | null; reviewed_at: string | null;
  has_thumbnail: boolean; thumbnail_source: string | null; thumbnail_frame: number | null; thumbnail_candidates: { index: number; frame: number }[] | null;
  main_start_frame: number; total_frames: number | null; lower_third_text: string | null; branding_template_name: string | null;
  metadata_updated_at: string | null; upload_info?: { aspect_cropped: boolean };
  stack?: StackInfo | null;     // set for stacked two-clip exports (preset is then "vertical")
  lifecycle: Lifecycle;         // the one status people see: draft -> in review -> approved -> published (or rejected / failed)
  needs_alert: boolean;         // failed or rejected and not yet dismissed
  published_count: number; published_platforms: string[]; scheduled_count: number; next_scheduled_at: string | null;
}

export type Lifecycle = "draft" | "in_review" | "approved" | "published" | "rejected" | "failed" | "cancelled" | "expired";
export type Tone = "ok" | "warn" | "bad" | "muted" | "info";
/** Words for every status: `label` on cards and rows, `short` on the filter buttons. */
export const LIFECYCLE: Record<Lifecycle, { label: string; short: string; tone: Tone }> = {
  draft: { label: "Draft (preparing)", short: "Draft", tone: "muted" },
  in_review: { label: "In review (yet to approve)", short: "In review", tone: "warn" },
  approved: { label: "Approved (yet to publish)", short: "Approved", tone: "info" },
  published: { label: "Published", short: "Published", tone: "ok" },
  rejected: { label: "Rejected", short: "Rejected", tone: "bad" },
  failed: { label: "Failed", short: "Failed", tone: "bad" },
  cancelled: { label: "Cancelled", short: "Cancelled", tone: "muted" },
  expired: { label: "Expired", short: "Expired", tone: "muted" },
};
export const FILTER_STATUSES: Lifecycle[] = ["draft", "in_review", "approved", "published", "rejected", "failed"];

export interface TextTemplate { id: number; name: string; platform: "any" | "youtube" | "facebook" | "instagram" | "x"; kind: "title" | "description"; body: string; created_by: number | null; created_by_name: string | null; can_edit: boolean }

export const fmtBytes = (n: number) => {
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; let x = n;
  while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
  return `${x.toFixed(i ? 1 : 0)} ${u[i]}`;
};
export const fmtDur = (s: number | null) => {
  if (s == null) return "-";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60);
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
};
/** 12 345 -> "12,345"; 15 200 -> "15.2k"; missing -> "–". */
export const fmtNum = (n: number | null | undefined) => (n == null ? "–" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "k" : n.toLocaleString());
/** A moment as the text a <input type="datetime-local"> wants (the browser's own time zone). */
export const toLocalInput = (d: Date) => { const p = (x: number) => String(x).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };
export const fmtDate = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "-");

export interface Publication {
  id: number; export_id: number; account_id: number; platform: "youtube" | "facebook" | "instagram" | "x"; mode: "live" | "dry_run";
  state: "queued" | "running" | "waiting" | "published" | "failed" | "cancelled" | "needs_attention" | "dry_run_done";
  account_label: string; account_name: string | null; external_id: string | null; external_url: string | null; attempts: number;
  error_class: string | null; last_error: string | null; warnings: string[]; metadata: Record<string, any>; progress_steps: string[];
  created_at: string; finished_at: string | null; next_run_at: string | null; requested_by_name: string | null; deduplicated?: boolean;
  scheduled_at: string | null; scheduled: boolean;                       // scheduled = waiting for its time and not started yet
  metrics_status: string | null; metrics_detail: string | null; metrics_checked_at: string | null;
  metrics: { views: number | null; likes: number | null; comments: number | null; shares: number | null; saves: number | null; reach: number | null; fetched_at: string | null };
}
export interface TargetAccount { id: number; label: string; external_name: string | null; enabled: boolean; credential_status: string; status_detail: string | null; privacy?: string }
export interface TargetPlatform { platform: string; mode: "off" | "dry_run" | "live"; configured_mode: string; default_privacy?: string; accounts: TargetAccount[] }
export const PLATFORM_NAME: Record<string, string> = { youtube: "YouTube", facebook: "Facebook Reels", instagram: "Instagram Reels", x: "X" };

export interface PendingClip {
  id: number; name: string | null; recording_id: number; recording: string; recording_state: string; in_tc: string; out_tc: string | null; until_end: boolean; instant?: boolean;
  preset: string; state: "waiting" | "created" | "failed" | "cancelled"; message: string | null; export_id: number | null; created_at: string; created_by_name: string;
}

export interface Piece { recording_id: number; filename: string; in_frame: number; out_frame: number; n_frames: number; in_tc: string; out_tc: string; fps: string }

/** A piece sent from the editor's mpv player and waiting in AirCast. Same fields as Piece, plus its id on the server. */
export interface StagedPiece extends Piece { id: number; position: number; source: string; length_s: number; file_in_frame: number; file_out_frame: number }
export interface StagedPieces { items: StagedPiece[]; stale: number; max_pieces: number }
export interface MpvToken { id: number; label: string; scope: string; created_at: string; last_used_at: string | null; revoked_at: string | null }

export interface LiveItem {
  id: number; filename: string; size_bytes: number; first_seen: string; last_growth: string | null; preview: boolean; preview_job: string | null;
  start_tc: string | null; mode: "copy" | "transcode" | null; viewable_until_s: number; viewable_until_tc: string | null; segments: number; selected: boolean;
}
export interface LiveDetail extends Omit<LiveItem, "segments"> { segments: { name: string; start: number; end: number }[]; running: boolean; recording_state: string }

export interface LicenseInfo {
  enforced: boolean; state: "not_configured" | "valid" | "expiring" | "grace" | "expired" | "unlicensed" | "invalid"; blocking: boolean; message: string;
  customer: string | null; kind: string | null; expires: string | null; days_left: number | null; clock_warning: string | null;
  // admin only
  install_id?: string; hardware_id?: string; licence_id?: string | null; issued?: string | null; grace_days?: number | null; on_expiry?: string | null;
  max_users?: number | null; users_active?: number; note?: string | null; installed_at?: string | null;
}
