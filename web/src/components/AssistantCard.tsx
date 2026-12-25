import type { ChatResponse, Scheme } from "../api";
import { Icon } from "../icons";
import { cardStyle, figureParts, sourceLabel, splitSchemeList } from "../presentation";

interface Props {
  response: ChatResponse;
  schemes: Scheme[];
  /** For clarify cards: re-ask the question for the chosen scheme. */
  onPickScheme?: (scheme: Scheme) => void;
  onRetry?: () => void;
}

/**
 * Every assistant card: (1) type label with icon, (2) answer (≤ 3 sentences),
 * (3) exactly one source chip (new tab), (4) "Last updated from sources" footer.
 */
export function AssistantCard({ response: r, schemes, onPickScheme, onRetry }: Props) {
  const style = cardStyle(r);
  const showsList = (r.type === "clarify" || r.type === "out_of_scope") && schemes.length > 0;
  const text = showsList ? splitSchemeList(r.answer).lead : r.answer;
  const scheme = schemes.find((s) => s.id === r.scheme_id)?.name;

  return (
    <article className={`card card-${style.tone}`} aria-label={`${style.label} answer`}>
      <div className="card-head">
        <span className={`type-label type-${style.tone}`}>
          <Icon name={style.icon} size={14} />
          {style.label}
        </span>
        {scheme && r.type === "answer" && <span className="card-scheme">{scheme}</span>}
      </div>

      <p className="card-text">
        {style.tone === "fact"
          ? figureParts(text).map((p, i) => (p.figure ? <strong key={i} className="figure">{p.text}</strong> : p.text))
          : text}
      </p>

      {showsList &&
        (r.type === "clarify" && onPickScheme ? (
          <ul className="tag-list" aria-label="Choose a scheme">
            {schemes.map((s) => (
              <li key={s.id}>
                <button type="button" className="chip chip-scheme" onClick={() => onPickScheme(s)}>
                  {s.name}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <ul className="tag-list" aria-label="Schemes covered">
            {schemes.map((s) => (
              <li key={s.id} className="tag">{s.name}</li>
            ))}
          </ul>
        ))}

      {r.type === "refusal" && (
        <p className="card-hint">Try asking about a fact instead, e.g. its exit load or expense ratio.</p>
      )}

      <div className="card-foot">
        <div className="card-source-row">
          <a className="source-chip" href={r.citation} target="_blank" rel="noopener noreferrer">
            <Icon name="link" size={13} />
            <span>Source: {sourceLabel(r, schemes)}</span>
            <Icon name="external-link" size={12} />
            <span className="visually-hidden"> (opens in a new tab)</span>
          </a>
          {r.type === "unavailable" && onRetry && (
            <button type="button" className="button-secondary" onClick={onRetry}>
              <Icon name="refresh" size={14} /> Try again
            </button>
          )}
        </div>
        <p className="card-footer">{r.footer}</p>
      </div>
    </article>
  );
}
