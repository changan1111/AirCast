import { ReactNode } from "react";

/** Standard page title with an optional one-line explanation and an optional right-hand action area. */
export default function PageHead({ title, sub, children }: { title: string; sub?: string; children?: ReactNode }) {
  return (
    <div className="page-head" data-tour="page-head">
      <div>
        <h2>{title}</h2>
        {sub && <p className="page-sub">{sub}</p>}
      </div>
      {children && <div className="btnrow" style={{ margin: 0 }}>{children}</div>}
    </div>
  );
}
