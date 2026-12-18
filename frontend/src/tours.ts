/** Guided-tour content. Add or edit steps here; no other code needs to change.
 *  `target` is any CSS selector (we mostly use [data-tour="..."]). A step with no target is shown in the centre of the screen.
 *  Steps whose target is not on the page (for example a menu item your role cannot see) are skipped automatically. */
export interface TourStep { target?: string; title: string; body: string; }
export interface TourDef { id: string; name: string; steps: TourStep[]; }

export const TOURS: Record<string, TourDef> = {
  overview: {
    id: "overview", name: "App overview",
    steps: [
      { title: "Welcome to AirCast", body: "A 1-minute look around. Use the Next button or the arrow keys. Press Esc any time to leave." },
      { target: '[data-tour="nav-library"]', title: "Recordings", body: "Start here. Every finished broadcast recording appears in this list. Pick one to cut a clip from it." },
      { target: '[data-tour="nav-live"]', title: "Live", body: "Clip from a recording that is still being written. AirCast cuts it from the finished file." },
      { target: '[data-tour="nav-exports"]', title: "Exports", body: "Your finished clips. Download them, send them for review, or publish them." },
      { target: '[data-tour="nav-review"]', title: "Review", body: "Approvers check clips here and approve them before anything goes online." },
      { target: '[data-tour="nav-calendar"]', title: "Calendar", body: "See what was posted and what is waiting for its time." },
      { target: '[data-tour="nav-performance"]', title: "Performance", body: "Views, likes and shares, so you can see which clips work." },
      { target: '[data-tour="nav-monitor"]', title: "Monitor", body: "Is publishing healthy right now? A red or amber number here means something needs attention." },
      { target: '[data-tour="nav-admin"]', title: "Admin", body: "Users, branding, publishing accounts and the licence." },
      { target: '[data-tour="help"]', title: "Help is always here", body: "Click Help on any page to get a tour of that page. You can replay this overview from the same menu." },
    ],
  },
  library: {
    id: "library", name: "Recordings page",
    steps: [
      { target: '[data-tour="page-head"]', title: "Recordings", body: "Pick a finished recording, mark In and Out, and export a social-ready clip." },
      { target: '.filters', title: "Find a recording", body: "Type any word of the name (any order), or choose a date range. The last box switches between completed recordings and everything." },
      { target: '.seg', title: "Sort and view", body: "Sort by name, size or date. Click the same button again to reverse the order. Use List or Thumbnails on the right." },
      { target: 'table.grid, .thumbgrid', title: "Open a recording", body: "Click any COMPLETE row to open it in the editor. Rows marked “in progress” still have your marks saved. Resting the pointer on a row starts preparing its preview." },
      { target: '.pager', title: "More pages", body: "Use Prev and Next to move through the list." },
    ],
  },
  editor: {
    id: "editor", name: "Clip editor",
    steps: [
      { target: '[data-tour="video"]', title: "Preview", body: "This is a light preview of the recording. The final clip is always cut from the original file, not from this preview." },
      { target: '[data-tour="transport"]', title: "Play and step", body: "Space plays or pauses. ← and → move one frame. Shift with the arrows moves one second. The timecode shows exactly where you are." },
      { target: '[data-tour="timeline"]', title: "Timeline", body: "Click or drag to scrub. The blue band is your selected clip. Thin ticks show where one recording file ends and the next begins." },
      { target: '[data-tour="marks"]', title: "Mark In and Out", body: "Move to the start and press I (or Set In). Move to the end and press O (or Set Out). You can also type a timecode and press Enter." },
      { target: '.layoutpick', title: "Choose the screen layout", body: "16:9 for YouTube and TV, 9:16 for Shorts and Reels, 1:1 for feed posts, or a news layout with a text pane. The drawing shows where each clip goes." },
      { target: '[data-tour="export-panel"]', title: "Export settings", body: "Pick a branding template, add optional lower-third text, and give the clip a name. In, Out and Length are summarised here." },
      { target: '[data-tour="pieces"]', title: "Join several parts (optional)", body: "Mark one range, press “Add as piece”, then mark another. AirCast joins the pieces in order." },
      { target: '[data-tour="export-btn"]', title: "Export", body: "When the marks are valid this turns on. You will review the finished clip before anything is published." },
    ],
  },
  exports: {
    id: "exports", name: "Exports page",
    steps: [
      { target: '[data-tour="page-head"]', title: "Exports", body: "Every clip you have made, with its progress." },
      { target: '.filters', title: "Filter", body: "Narrow the list by status or search to find a clip quickly." },
      { target: 'table.grid', title: "Your clips", body: "Click a clip to open it: preview, download, send for review and publish." },
    ],
  },
  live: {
    id: "live", name: "Live page",
    steps: [
      { target: '[data-tour="page-head"]', title: "Live recordings", body: "Use this when the recording is still being written." },
      { target: 'table.grid', title: "Your live requests", body: "Each row is a range you asked for. AirCast cuts it when the recording is finished." },
    ],
  },
  review: {
    id: "review", name: "Review queue",
    steps: [
      { target: '[data-tour="page-head"]', title: "Review queue", body: "Clips waiting for your approval appear here." },
      { target: 'table.grid', title: "Check and approve", body: "Open a clip, watch it, then approve it or send it back with a reason." },
    ],
  },
  calendar: {
    id: "calendar", name: "Calendar",
    steps: [
      { target: '[data-tour="page-head"]', title: "Calendar", body: "Posted and scheduled clips. Times use your computer's time zone." },
      { target: '.cal', title: "Month view", body: "Use Previous, Next and Today to move around. Click a day to see its posts below." },
    ],
  },
  performance: {
    id: "performance", name: "Performance",
    steps: [
      { target: '[data-tour="page-head"]', title: "Performance", body: "Change the period or platform here." },
      { target: '.kpis', title: "Headline numbers", body: "Posts, views, engagement and averages for the chosen period." },
    ],
  },
  monitor: {
    id: "monitor", name: "Publishing monitor",
    steps: [
      { target: '[data-tour="page-head"]', title: "Publishing monitor", body: "This page refreshes by itself every 20 seconds." },
      { target: '.kpis', title: "Health at a glance", body: "Red means a problem, amber means a warning. Scheduled and queued counts show what is coming." },
    ],
  },
  admin: {
    id: "admin", name: "Administration",
    steps: [
      { target: '[data-tour="page-head"]', title: "Administration", body: "Users, branding, publishing and licence." },
      { target: '.tabs', title: "Tabs", body: "Status, Users, Branding, Publishing, Licence, Jobs and Audit. Click a tab to switch." },
    ],
  },
};

/** Which tour belongs to which page. */
export function tourForPath(path: string): string | null {
  if (path === "/recordings") return "library";
  if (path === "/") return null;
  if (path.startsWith("/rec/")) return "editor";
  const first = path.split("/")[1];
  return first && TOURS[first] ? first : null;
}
