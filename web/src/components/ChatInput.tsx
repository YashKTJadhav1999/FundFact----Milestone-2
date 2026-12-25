import { useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icon } from "../icons";
import { detectPII } from "../pii";

export const MAX_CHARS = 500;
const WARN_AT = 450;

interface Props {
  busy: boolean;
  piiNotice: string;
  onSend: (text: string) => void;
}

export function ChatInput({ busy, piiNotice, onSend }: Props) {
  const [text, setText] = useState("");
  const id = useId();
  const pii = detectPII(text);
  const length = text.length;
  const tooLong = length > MAX_CHARS;
  const empty = text.trim().length === 0;
  const blocked = busy || empty || tooLong || pii.length > 0;

  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (blocked) return;
    onSend(text.trim());
    setText("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  const counterClass = tooLong ? "counter over" : length > WARN_AT ? "counter warn" : "counter";

  return (
    <form className="composer" onSubmit={submit}>
      {pii.length > 0 && (
        <div className="pii-banner" role="alert">
          <Icon name="lock" size={16} />
          <span>
            This looks like personal information ({pii.join(", ")}). Please remove it: I don't need it to answer.
          </span>
        </div>
      )}
      <div className={`input-box${pii.length ? " has-pii" : ""}`}>
        <label htmlFor={id} className="visually-hidden">Your question</label>
        <textarea
          id={id}
          value={text}
          rows={2}
          placeholder="Ask a factual question about an HDFC Mutual Fund scheme…"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          aria-describedby={`${id}-help ${id}-count`}
          aria-invalid={tooLong || pii.length > 0}
        />
        <div className="input-actions">
          <span id={`${id}-count`} className={counterClass} aria-live="polite">
            {length} / {MAX_CHARS}
          </span>
          <button type="submit" className="send-button" disabled={blocked} aria-label="Send question">
            <Icon name="arrow-up" size={18} />
          </button>
        </div>
      </div>
      <p id={`${id}-help`} className="helper">
        {tooLong ? `Please keep questions under ${MAX_CHARS} characters.` : piiNotice}
      </p>
    </form>
  );
}
