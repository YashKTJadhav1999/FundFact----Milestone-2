import { Icon } from "../icons";
import type { Theme } from "../theme";

interface Props {
  title: string;
  disclaimer: string;
  theme: Theme;
  onToggleTheme: () => void;
  onOpenSidebar: () => void;
}

/** Top bar of the workspace: thread title, disclaimer badge, Day/Night toggle. */
export function Header({ title, disclaimer, theme, onToggleTheme, onOpenSidebar }: Props) {
  const next = theme === "dark" ? "day" : "night";
  return (
    <header className="topbar">
      <button type="button" className="icon-button menu-button" onClick={onOpenSidebar} aria-label="Open threads">
        <Icon name="menu" size={20} />
      </button>
      <div className="topbar-title">
        <h1>{title}</h1>
        <p>HDFC Mutual Fund · scheme facts from official sources</p>
      </div>
      <div className="topbar-actions">
        <span className="badge" title={disclaimer}>
          <Icon name="shield-check" size={14} />
          <span className="badge-full">{disclaimer}</span>
          <span className="badge-short" aria-hidden="true">Facts only</span>
        </span>
        <button
          type="button"
          className="theme-toggle"
          onClick={onToggleTheme}
          aria-label={`Switch to ${next} mode`}
          title={`Switch to ${next} mode`}
        >
          <span className={`theme-option${theme === "light" ? " on" : ""}`} aria-hidden="true">
            <Icon name="sun" size={15} />
            <span>Day</span>
          </span>
          <span className={`theme-option${theme === "dark" ? " on" : ""}`} aria-hidden="true">
            <Icon name="moon" size={15} />
            <span>Night</span>
          </span>
        </button>
      </div>
    </header>
  );
}
