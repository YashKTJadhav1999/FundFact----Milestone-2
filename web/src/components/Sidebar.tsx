import { useState } from "react";
import { Icon } from "../icons";
import { groupThreads, timeLabel, type Thread } from "../threads";

interface Props {
  threads: Thread[];
  activeId: string | null;
  open: boolean;
  onNew: () => void;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}

export function Sidebar({ threads, activeId, open, onNew, onSelect, onDelete, onClose }: Props) {
  const [confirming, setConfirming] = useState<string | null>(null);
  const groups = groupThreads(threads);

  return (
    <>
      <div className={`scrim${open ? " show" : ""}`} onClick={onClose} aria-hidden="true" />
      <aside className={`sidebar${open ? " open" : ""}`} aria-label="Threads">
        <div className="sidebar-top">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              <Icon name="shield-check" size={18} />
            </span>
            <div className="brand-text">
              <span className="brand-name">FundFacts</span>
              <span className="brand-sub">Mutual fund facts desk</span>
            </div>
            <button type="button" className="icon-button sidebar-close" onClick={onClose} aria-label="Close threads">
              <Icon name="x" size={18} />
            </button>
          </div>

          <button type="button" className="new-thread" onClick={onNew}>
            <Icon name="plus" size={16} />
            New thread
          </button>
        </div>

        <nav className="thread-nav" aria-label="Chat history">
          {groups.length === 0 ? (
            <p className="thread-empty">
              <Icon name="message" size={16} />
              Your questions will appear here.
            </p>
          ) : (
            groups.map((g) => (
              <section key={g.label} className="thread-group">
                <h2 className="thread-group-label">{g.label}</h2>
                <ul>
                  {g.threads.map((t) => (
                    <li key={t.id} className={`thread-item${t.id === activeId ? " active" : ""}`}>
                      {confirming === t.id ? (
                        <div className="thread-confirm" role="group" aria-label={`Delete “${t.title}”?`}>
                          <span>Delete this thread?</span>
                          <div className="thread-confirm-actions">
                            <button
                              type="button"
                              className="confirm-delete"
                              onClick={() => {
                                setConfirming(null);
                                onDelete(t.id);
                              }}
                            >
                              Delete
                            </button>
                            <button type="button" className="confirm-cancel" onClick={() => setConfirming(null)}>
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="thread-select"
                            onClick={() => onSelect(t.id)}
                            aria-current={t.id === activeId ? "page" : undefined}
                          >
                            <span className="thread-title">{t.title}</span>
                            <span className="thread-meta">
                              {timeLabel(t.updatedAt)} · {t.messages.filter((m) => m.kind === "user").length} q
                            </span>
                          </button>
                          <button
                            type="button"
                            className="icon-button thread-delete"
                            onClick={() => setConfirming(t.id)}
                            aria-label={`Delete thread: ${t.title}`}
                            title="Delete thread"
                          >
                            <Icon name="trash" size={15} />
                          </button>
                        </>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            ))
          )}
        </nav>

        <div className="sidebar-foot">
          <Icon name="lock" size={14} />
          <span>History stays in this browser only. Personal details are never stored.</span>
        </div>
      </aside>
    </>
  );
}
