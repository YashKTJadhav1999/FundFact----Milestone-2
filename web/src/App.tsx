import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, FALLBACK_META, fetchMeta, sendChat, type Meta, type Scheme } from "./api";
import { AssistantCard } from "./components/AssistantCard";
import { ChatInput } from "./components/ChatInput";
import { Header } from "./components/Header";
import { InfoRail } from "./components/InfoRail";
import { Sidebar } from "./components/Sidebar";
import { ErrorCard, LoadingCard, Toast, UserBubble } from "./components/StatusCards";
import { WelcomePanel } from "./components/WelcomePanel";
import { maskPII } from "./pii";
import { useTheme } from "./theme";
import {
  loadActiveId, loadThreads, newId, saveActiveId, saveThreads, titleFrom, type Message, type Thread,
} from "./threads";

const threadsAtStart = () => loadThreads();

export default function App() {
  const [meta, setMeta] = useState<Meta>(FALLBACK_META);
  const [threads, setThreads] = useState<Thread[]>(loadThreads);
  // null = a new, empty thread. After a reload, the last open thread is shown again.
  const [activeId, setActiveId] = useState<string | null>(() => loadActiveId(threadsAtStart()));
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const abort = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const active = threads.find((t) => t.id === activeId) ?? null;
  const messages = active?.messages ?? [];

  useEffect(() => {
    const ctrl = new AbortController();
    fetchMeta(ctrl.signal).then(setMeta).catch(() => undefined); // keep fallback text if /api/meta fails
    return () => ctrl.abort();
  }, []);

  useEffect(() => saveThreads(threads), [threads]);
  useEffect(() => saveActiveId(activeId), [activeId]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages.length, busy]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 6000);
    return () => clearTimeout(t);
  }, [toast]);

  const update = useCallback((id: string, fn: (t: Thread) => Thread) => {
    setThreads((ts) => ts.map((t) => (t.id === id ? { ...fn(t), updatedAt: Date.now() } : t)));
  }, []);

  const append = useCallback(
    (id: string, m: Message) => update(id, (t) => ({ ...t, messages: [...t.messages, m] })),
    [update],
  );

  const ask = useCallback(
    async (query: string, opts: { showUser?: boolean } = {}) => {
      if (busy) return;
      const showUser = opts.showUser ?? true;
      let tid = activeId;
      if (!tid) {
        tid = newId();
        const now = Date.now();
        const thread: Thread = {
          id: tid, title: titleFrom(maskPII(query)), createdAt: now, updatedAt: now, contextScheme: null, messages: [],
        };
        setThreads((ts) => [thread, ...ts]);
        setActiveId(tid);
      }
      const threadId = tid;
      const context = threads.find((t) => t.id === threadId)?.contextScheme ?? null;
      if (showUser) append(threadId, { id: newId(), kind: "user", text: maskPII(query) });

      setBusy(true);
      const ctrl = new AbortController();
      abort.current = ctrl;
      try {
        const response = await sendChat(query, context, ctrl.signal);
        const stored = response.type === "pii_blocked" ? "" : maskPII(query);
        update(threadId, (t) => ({
          ...t,
          contextScheme: response.scheme_id ?? t.contextScheme,
          messages: [...t.messages, { id: newId(), kind: "assistant", query: stored, response }],
        }));
      } catch (e) {
        if (ctrl.signal.aborted) return;
        if (e instanceof ApiError && e.status === 429) {
          setToast("You're asking quickly! Please wait a few seconds and try again.");
        } else if (e instanceof ApiError && e.status < 500) {
          setToast(e.message);
        } else {
          append(threadId, {
            id: newId(), kind: "error", query,
            message: "Couldn't reach the server. Check your connection and try again.",
          });
        }
      } finally {
        if (abort.current === ctrl) {
          abort.current = null;
          setBusy(false);
        }
      }
    },
    [busy, activeId, threads, append, update],
  );

  function stopRequest() {
    abort.current?.abort();
    abort.current = null;
    setBusy(false);
  }

  function newThread() {
    stopRequest();
    setActiveId(null);
    setToast(null);
    setSidebarOpen(false);
  }

  function selectThread(id: string) {
    if (id !== activeId) stopRequest();
    setActiveId(id);
    setSidebarOpen(false);
  }

  function deleteThread(id: string) {
    if (id === activeId) {
      stopRequest();
      setActiveId(null);
    }
    setThreads((ts) => ts.filter((t) => t.id !== id));
  }

  function pickScheme(query: string, scheme: Scheme) {
    ask(`${query} (${scheme.name})`);
  }

  function retry(messageId: string, query: string) {
    if (activeId) update(activeId, (t) => ({ ...t, messages: t.messages.filter((x) => x.id !== messageId) }));
    ask(query, { showUser: false });
  }

  const empty = messages.length === 0 && !busy;

  return (
    <div className="shell">
      <Sidebar
        threads={threads}
        activeId={activeId}
        open={sidebarOpen}
        onNew={newThread}
        onSelect={selectThread}
        onDelete={deleteThread}
        onClose={() => setSidebarOpen(false)}
      />

      <div className="workspace">
        <Header
          title={active?.title ?? "New thread"}
          disclaimer={meta.disclaimer}
          theme={theme}
          onToggleTheme={toggleTheme}
          onOpenSidebar={() => setSidebarOpen(true)}
        />

        {toast && <Toast message={toast} onClose={() => setToast(null)} />}

        <div className="workspace-body">
          <div className="chat-column">
            <main className="chat-scroll">
              <div className="chat-inner">
                {empty ? (
                  <WelcomePanel meta={meta} onAsk={(q) => ask(q)} />
                ) : (
                  <section className="conversation" aria-live="polite" aria-relevant="additions" aria-label="Conversation">
                    {messages.map((m) => {
                      if (m.kind === "user") return <UserBubble key={m.id} text={m.text} />;
                      if (m.kind === "error")
                        return <ErrorCard key={m.id} message={m.message} onRetry={() => retry(m.id, m.query)} />;
                      return (
                        <AssistantCard
                          key={m.id}
                          response={m.response}
                          schemes={meta.schemes}
                          onPickScheme={(s) => pickScheme(m.query, s)}
                          onRetry={() => retry(m.id, m.query)}
                        />
                      );
                    })}
                    {busy && <LoadingCard />}
                    <div ref={endRef} />
                  </section>
                )}
              </div>
            </main>

            <div className="bottom">
              <div className="chat-inner">
                <ChatInput busy={busy} piiNotice={meta.pii_notice} onSend={(q) => ask(q)} />
                <footer className="page-footer">
                  {meta.disclaimer} · Sources: scheme pages, AMFI, SEBI, KFintech · Answers may lag official
                  disclosures by a day.
                </footer>
              </div>
            </div>
          </div>

          <InfoRail meta={meta} />
        </div>
      </div>
    </div>
  );
}
