// Chat threads, kept in this browser only (localStorage). The backend stays stateless:
// a thread's last scheme is sent as `context_scheme_id` so follow-ups resolve.
//
// Privacy: user text is stored masked (maskPII), and the query of a PII-blocked
// reply is not stored at all. Error cards are never stored.

import type { ChatResponse } from "./api";

export type Message =
  | { id: string; kind: "user"; text: string }
  | { id: string; kind: "assistant"; query: string; response: ChatResponse }
  | { id: string; kind: "error"; query: string; message: string };

export interface Thread {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  contextScheme: string | null;
  messages: Message[];
}

export const STORAGE_KEY = "fundfacts.threads.v1";
export const ACTIVE_KEY = "fundfacts.activeThread";
export const MAX_THREADS = 50;
const TITLE_CHARS = 60;

export function newId(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function titleFrom(text: string): string {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > TITLE_CHARS ? `${t.slice(0, TITLE_CHARS - 1).trimEnd()}…` : t || "New thread";
}

function isThread(x: unknown): x is Thread {
  const t = x as Thread;
  return !!t && typeof t.id === "string" && typeof t.title === "string" && Array.isArray(t.messages)
    && typeof t.updatedAt === "number";
}

export function loadThreads(): Thread[] {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(isThread).sort((a, b) => b.updatedAt - a.updatedAt);
  } catch {
    return [];
  }
}

export function saveThreads(threads: Thread[]): void {
  const stored = threads
    .filter((t) => t.messages.length > 0)
    .slice(0, MAX_THREADS)
    .map((t) => ({ ...t, messages: t.messages.filter((m) => m.kind !== "error") }));
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(stored));
  } catch {
    /* storage full or disabled: history just isn't kept */
  }
}

export interface ThreadGroup {
  label: string;
  threads: Thread[];
}

/** Today / Yesterday / Previous 7 days / Older, newest first. */
export function groupThreads(threads: Thread[], now = Date.now()): ThreadGroup[] {
  const start = new Date(now);
  start.setHours(0, 0, 0, 0);
  const today = start.getTime();
  const day = 86_400_000;
  const buckets: [string, (t: number) => boolean][] = [
    ["Today", (t) => t >= today],
    ["Yesterday", (t) => t >= today - day && t < today],
    ["Previous 7 days", (t) => t >= today - 7 * day && t < today - day],
    ["Older", (t) => t < today - 7 * day],
  ];
  const sorted = [...threads].sort((a, b) => b.updatedAt - a.updatedAt);
  return buckets
    .map(([label, test]) => ({ label, threads: sorted.filter((t) => test(t.updatedAt)) }))
    .filter((g) => g.threads.length > 0);
}

export function timeLabel(ts: number, now = Date.now()): string {
  const d = new Date(ts);
  const sameDay = new Date(now).toDateString() === d.toDateString();
  return sameDay
    ? d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

export function loadActiveId(threads: Thread[]): string | null {
  try {
    const id = globalThis.localStorage?.getItem(ACTIVE_KEY);
    return id && threads.some((t) => t.id === id) ? id : null;
  } catch {
    return null;
  }
}

export function saveActiveId(id: string | null): void {
  try {
    if (id) globalThis.localStorage?.setItem(ACTIVE_KEY, id);
    else globalThis.localStorage?.removeItem(ACTIVE_KEY);
  } catch {
    /* ignore */
  }
}
