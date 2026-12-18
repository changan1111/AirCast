export type Range = "all" | "today" | "yesterday" | "week";

const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const daysAgo = (d: Date) => Math.round((startOfDay(new Date()).getTime() - startOfDay(d).getTime()) / 86400000);
const clock = (d: Date) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

/** True when the moment falls in the chosen range (computer's time zone). "all" accepts everything. */
export function inRange(iso: string | null | undefined, r: Range) {
  if (r === "all") return true;
  if (!iso) return false;
  const n = daysAgo(new Date(iso));
  return r === "today" ? n === 0 : r === "yesterday" ? n === 1 : n >= 0 && n <= 6;
}

/** "Today 06:30", "Yesterday 21:10", "Mon 14:00", "14 Dec 14:00". */
export function whenLabel(iso: string | null | undefined) {
  if (!iso) return "-";
  const d = new Date(iso), n = daysAgo(d);
  if (n === 0) return `Today ${clock(d)}`;
  if (n === 1) return `Yesterday ${clock(d)}`;
  if (n > 1 && n < 7) return `${d.toLocaleDateString([], { weekday: "short" })} ${clock(d)}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${clock(d)}`;
}

const OPTIONS: [Range, string][] = [["all", "All"], ["today", "Today"], ["yesterday", "Yesterday"], ["week", "Last 7 days"]];

/** The All / Today / Yesterday chips used on Recordings, Exports and Review. */
export default function RangeChips({ value, onChange }: { value: Range; onChange: (r: Range) => void }) {
  return (
    <div className="fchips" role="group" aria-label="Show clips from">
      {OPTIONS.map(([r, label]) => <button key={r} className={`fchip${value === r ? " on" : ""}`} aria-pressed={value === r} onClick={() => onChange(r)}>{label}</button>)}
    </div>
  );
}
