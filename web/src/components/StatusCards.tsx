import { Icon } from "../icons";

export function LoadingCard() {
  return (
    <article className="card card-neutral loading-card" aria-label="Loading answer" aria-busy="true">
      <div className="loading-row">
        <span className="dots" aria-hidden="true"><span /><span /><span /></span>
        <span>Checking official sources…</span>
      </div>
      <div className="skeleton" aria-hidden="true" />
      <div className="skeleton short" aria-hidden="true" />
    </article>
  );
}

export function ErrorCard({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <article className="card card-neutral" role="alert">
      <span className="type-label type-neutral">
        <Icon name="alert-triangle" size={14} />
        Connection problem
      </span>
      <p className="card-text">{message}</p>
      <button type="button" className="button-secondary" onClick={onRetry}>
        <Icon name="refresh" size={14} /> Retry
      </button>
    </article>
  );
}

export function UserBubble({ text }: { text: string }) {
  return (
    <div className="user-row">
      <p className="user-bubble">{text}</p>
    </div>
  );
}

export function Toast({ message, onClose }: { message: string; onClose: () => void }) {
  return (
    <div className="toast" role="status">
      <Icon name="info" size={16} />
      <span>{message}</span>
      <button type="button" className="toast-close" onClick={onClose} aria-label="Dismiss">
        ×
      </button>
    </div>
  );
}
