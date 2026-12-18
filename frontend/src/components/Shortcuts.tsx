const ROWS: [string, string[]][] = [
  ["Play / pause", ["Space"]],
  ["Back / forward one frame", ["←", "→"]],
  ["Back / forward one second", ["Shift", "+", "←", "→"]],
  ["Set In at the current frame", ["I"]],
  ["Set Out at the current frame", ["O"]],
  ["Go to In", ["Q"]],
  ["Go to Out", ["W"]],
];
const OTHER: [string, string[]][] = [
  ["Show this list", ["?"]],
  ["Close a window or tour", ["Esc"]],
  ["Next / previous step in a tour", ["→", "←"]],
];
const Row = ({ r }: { r: [string, string[]] }) => (
  <tr><td>{r[0]}</td><td className="keys">{r[1].map((k, i) => (k === "+" ? <span key={i} className="muted"> + </span> : <kbd key={i}>{k}</kbd>))}</td></tr>
);

export default function Shortcuts() {
  return (
    <div>
      <h4 className="kh">In the clip editor</h4>
      <table className="kbtable"><tbody>{ROWS.map((r) => <Row key={r[0]} r={r} />)}</tbody></table>
      <h4 className="kh">Everywhere</h4>
      <table className="kbtable"><tbody>{OTHER.map((r) => <Row key={r[0]} r={r} />)}</tbody></table>
      <p className="muted small" style={{ marginBottom: 0 }}>Shortcuts do not fire while you are typing in a box.</p>
    </div>
  );
}
