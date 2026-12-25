import type { Meta } from "../api";
import { Icon } from "../icons";
import { exampleTopic } from "../presentation";

const TRUST = [
  { icon: "shield-check" as const, title: "Official sources only", text: "Every answer links to one source page." },
  { icon: "check" as const, title: "Facts, not opinions", text: "No advice, rankings or return predictions." },
  { icon: "lock" as const, title: "Private by design", text: "Personal details are blocked, never stored." },
];

export function WelcomePanel({ meta, onAsk }: { meta: Meta; onAsk: (q: string) => void }) {
  return (
    <section className="welcome" aria-labelledby="welcome-title">
      <p className="eyebrow">
        <span className="live-dot" aria-hidden="true" />
        Facts assistant · HDFC Mutual Fund
      </p>
      <h2 id="welcome-title" className="welcome-title">{meta.welcome}</h2>
      <p className="welcome-sub">{meta.subtitle}</p>

      <p className="section-label">Try an example question</p>
      <ul className="example-grid">
        {meta.examples.map((q) => {
          const topic = exampleTopic(q);
          return (
            <li key={q}>
              <button type="button" className="example-card" onClick={() => onAsk(q)}>
                <span className="example-icon" aria-hidden="true">
                  <Icon name={topic.icon} size={18} />
                </span>
                <span className="example-topic" aria-hidden="true">{topic.label}</span>
                <span className="example-q">{q}</span>
              </button>
            </li>
          );
        })}
      </ul>

      <ul className="trust-strip">
        {TRUST.map((t) => (
          <li key={t.title}>
            <Icon name={t.icon} size={16} />
            <div>
              <p className="trust-title">{t.title}</p>
              <p className="trust-text">{t.text}</p>
            </div>
          </li>
        ))}
      </ul>

      {meta.schemes.length > 0 && (
        <div className="schemes-card">
          <p className="section-label">Schemes covered</p>
          <ul className="tag-list" aria-label="Schemes covered">
            {meta.schemes.map((s) => (
              <li key={s.id} className="tag">{s.name}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
