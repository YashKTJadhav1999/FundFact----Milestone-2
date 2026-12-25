import type { Meta } from "../api";
import { Icon, type IconName } from "../icons";
import { formatDate } from "../presentation";

export const TOPICS: { icon: IconName; label: string }[] = [
  { icon: "percent", label: "Expense ratio (TER)" },
  { icon: "clock", label: "Exit load & lock-in" },
  { icon: "database", label: "Minimum SIP & lump sum" },
  { icon: "gauge", label: "Riskometer & benchmark" },
  { icon: "users", label: "Fund managers" },
  { icon: "file-text", label: "Account statements" },
];

const WONT = ["Recommendations or “best fund” picks", "Returns, performance or predictions", "Personal data of any kind"];

/** Right-hand context panel on wide screens: coverage, freshness, scope, privacy. */
export function InfoRail({ meta }: { meta: Meta }) {
  return (
    <aside className="rail" aria-label="About this assistant">
      <section className="rail-card">
        <div className="rail-head">
          <h2>Coverage</h2>
          <span className="rail-count">{meta.schemes.length} schemes</span>
        </div>
        <p className="rail-sub">HDFC Mutual Fund · Direct Plan, Growth</p>
        <ul className="rail-schemes">
          {meta.schemes.map((s) => (
            <li key={s.id}>
              <span className="dot" aria-hidden="true" />
              {s.name}
            </li>
          ))}
        </ul>
      </section>

      <section className="rail-card">
        <div className="rail-head">
          <h2>Data freshness</h2>
          <span className="live-pill">
            <span className="live-dot" aria-hidden="true" />
            Daily
          </span>
        </div>
        <p className="rail-stat">{meta.last_updated ? formatDate(meta.last_updated) : "—"}</p>
        <p className="rail-sub">Last refresh from scheme pages, KFintech, AMFI and SEBI.</p>
      </section>

      <section className="rail-card">
        <h2>What I answer</h2>
        <ul className="rail-list">
          {TOPICS.map((t) => (
            <li key={t.label}>
              <Icon name={t.icon} size={15} />
              {t.label}
            </li>
          ))}
        </ul>
        <h2 className="rail-h2-gap">What I won't do</h2>
        <ul className="rail-list rail-list-muted">
          {WONT.map((w) => (
            <li key={w}>
              <Icon name="ban" size={15} />
              {w}
            </li>
          ))}
        </ul>
      </section>

      <p className="rail-note">
        <Icon name="lock" size={14} />
        {meta.pii_notice}
      </p>
    </aside>
  );
}
