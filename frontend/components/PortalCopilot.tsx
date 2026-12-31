"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, getOwnerToken } from "../lib/auth";

export interface CopilotThreadSummary {
  id: number;
  portal_scope: string;
  workspace_id?: number | null;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface CopilotMessageItem {
  id: string | number;
  role: "user" | "assistant";
  content: string;
  suggestions?: string[];
  created_at?: string;
}

interface CopilotContextResponse {
  ok?: boolean;
  display_name?: string;
  email?: string;
  tier?: string;
  tier_label?: string;
  assistant_name?: string;
  is_super_admin?: boolean;
  is_business_owner?: boolean;
  accessible_store_count?: number;
  owned_business_count?: number;
  starter_suggestions?: string[];
  threads?: CopilotThreadSummary[];
}

interface PortalCopilotProps {
  portalScope: "store" | "business" | "admin" | "downloads";
  activeTab?: string;
  selectedBusinessId?: number;
  selectedPartnerSlug?: string;
  pagePath?: string;
}

const SOUND_PREF_KEY = "wf_copilot_sound_v1";
const DARK_PREF_KEY = "wf_copilot_dark_v1";

function playChime() {
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    if (ctx.state === "suspended") {
      void ctx.resume();
    }
    const now = ctx.currentTime;
    const tones = [
      { freq: 880, start: 0, dur: 0.09, gain: 0.055 },
      { freq: 1174.66, start: 0.08, dur: 0.14, gain: 0.07 },
    ];
    for (const t of tones) {
      const osc = ctx.createOscillator();
      const gainNode = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(t.freq, now + t.start);
      gainNode.gain.setValueAtTime(0.0001, now + t.start);
      gainNode.gain.exponentialRampToValueAtTime(t.gain, now + t.start + 0.015);
      gainNode.gain.exponentialRampToValueAtTime(0.0001, now + t.start + t.dur);
      osc.connect(gainNode);
      gainNode.connect(ctx.destination);
      osc.start(now + t.start);
      osc.stop(now + t.start + t.dur + 0.02);
    }
  } catch {
    // ignore Web Audio failure
  }
}

function renderFormattedText(text: string, darkMode = false): React.ReactNode {
  const lines = (text || "").split("\n");
  return lines.map((line, li) => {
    const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    return (
      <React.Fragment key={li}>
        {parts.map((part, pi) => {
          if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
            return <strong key={pi}>{part.slice(2, -2)}</strong>;
          }
          if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
            return (
              <code
                key={pi}
                className={`px-1 py-0.5 rounded font-mono text-[11px] ${
                  darkMode ? "bg-white/15 text-emerald-200" : "bg-black/10 text-slate-900"
                }`}
              >
                {part.slice(1, -1)}
              </code>
            );
          }
          return <React.Fragment key={pi}>{part}</React.Fragment>;
        })}
        {li < lines.length - 1 && <br />}
      </React.Fragment>
    );
  });
}

function formatShortDate(raw?: string): string {
  if (!raw) return "";
  try {
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

export default function PortalCopilot({
  portalScope,
  activeTab = "",
  selectedBusinessId = 0,
  selectedPartnerSlug = "",
  pagePath = "/",
}: PortalCopilotProps) {
  const [hidden, setHidden] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [activeView, setActiveView] = useState<"chat" | "history" | "settings">("chat");
  const [confirmNewOpen, setConfirmNewOpen] = useState(false);

  const [soundEnabled, setSoundEnabled] = useState(true);
  const [darkMode, setDarkMode] = useState(false);
  const [contextLoaded, setContextLoaded] = useState(false);
  const [displayName, setDisplayName] = useState("User");
  const [tierLabel, setTierLabel] = useState("Workspace");
  const [assistantName, setAssistantName] = useState("Lina");
  const [starters, setStarters] = useState<string[]>([]);
  const [threads, setThreads] = useState<CopilotThreadSummary[]>([]);

  const [activeThreadId, setActiveThreadId] = useState<number | null>(null);
  const [activeThreadTitle, setActiveThreadTitle] = useState<string>("New Conversation");
  const [messages, setMessages] = useState<CopilotMessageItem[]>([]);
  const [loadingThread, setLoadingThread] = useState(false);
  const [sending, setSending] = useState(false);
  const [inputText, setInputText] = useState("");
  const [copiedId, setCopiedId] = useState<string | number | null>(null);

  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setMounted(true);
    if (typeof window === "undefined") return;
    try {
      const saved = window.localStorage.getItem(SOUND_PREF_KEY);
      if (saved === "false") setSoundEnabled(false);
      const savedDark = window.localStorage.getItem(DARK_PREF_KEY);
      if (savedDark === "true") {
        setDarkMode(true);
      } else if (savedDark === "false") {
        setDarkMode(false);
      } else if (document.documentElement.classList.contains("dark")) {
        setDarkMode(true);
      }
    } catch {
      // ignore storage errors
    }
  }, []);

  const loadContext = useCallback(async () => {
    if (!getOwnerToken()) return;
    try {
      const res = await apiFetch(
        `/api/v1/copilot/context?portal_scope=${encodeURIComponent(portalScope)}`
      );
      if (!res.ok) return;
      const data = (await res.json()) as CopilotContextResponse;
      if (data.display_name) setDisplayName(data.display_name);
      if (data.tier_label) setTierLabel(data.tier_label);
      if (data.assistant_name) setAssistantName(data.assistant_name);
      if (Array.isArray(data.starter_suggestions)) setStarters(data.starter_suggestions);
      if (Array.isArray(data.threads)) setThreads(data.threads);
      setContextLoaded(true);
    } catch {
      // silent fail so dashboard UX stays smooth
    }
  }, [portalScope]);

  useEffect(() => {
    void loadContext();
  }, [loadContext]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, sending, open]);

  function toggleSound() {
    const next = !soundEnabled;
    setSoundEnabled(next);
    try {
      window.localStorage.setItem(SOUND_PREF_KEY, next ? "true" : "false");
    } catch {
      // ignore
    }
    if (next) playChime();
  }

  function toggleDarkMode() {
    const next = !darkMode;
    setDarkMode(next);
    try {
      window.localStorage.setItem(DARK_PREF_KEY, next ? "true" : "false");
    } catch {
      // ignore
    }
  }

  function startNewChat() {
    setActiveThreadId(null);
    setActiveThreadTitle("New Conversation");
    setMessages([]);
    setConfirmNewOpen(false);
    setActiveView("chat");
  }

  async function openThread(thread: CopilotThreadSummary) {
    setLoadingThread(true);
    setActiveView("chat");
    setConfirmNewOpen(false);
    try {
      const res = await apiFetch(`/api/v1/copilot/threads/${thread.id}`);
      if (!res.ok) return;
      const data = (await res.json()) as {
        id: number;
        title: string;
        messages: CopilotMessageItem[];
      };
      setActiveThreadId(data.id);
      setActiveThreadTitle(data.title || thread.title);
      setMessages(Array.isArray(data.messages) ? data.messages : []);
    } finally {
      setLoadingThread(false);
    }
  }

  async function handleDeleteThread(threadId: number, ev: React.MouseEvent) {
    ev.stopPropagation();
    try {
      const res = await apiFetch(`/api/v1/copilot/threads/${threadId}`, {
        method: "DELETE",
      });
      if (!res.ok) return;
      setThreads((prev) => prev.filter((t) => t.id !== threadId));
      if (activeThreadId === threadId) {
        startNewChat();
      }
    } catch {
      // ignore
    }
  }

  async function sendMessage(rawText: string) {
    const text = rawText.trim();
    if (!text || sending) return;
    setSending(true);
    setInputText("");
    setConfirmNewOpen(false);
    setActiveView("chat");

    const tempUserId = `u-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: "user", content: text },
    ]);

    try {
      const res = await apiFetch("/api/v1/copilot/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          thread_id: activeThreadId,
          message: text,
          portal_scope: portalScope,
          page_path: pagePath || (typeof window !== "undefined" ? window.location.pathname : "/"),
          active_tab: activeTab,
          selected_business_id: selectedBusinessId || 0,
          selected_partner_slug: selectedPartnerSlug || "",
        }),
      });
      const data = (await res.json().catch(() => ({}))) as {
        thread_id?: number;
        thread_title?: string;
        reply?: string;
        suggestions?: string[];
        detail?: string;
      };
      if (!res.ok) {
        throw new Error(data.detail || "Could not get assistant reply right now.");
      }
      if (data.thread_id) {
        setActiveThreadId(data.thread_id);
      }
      if (data.thread_title) {
        setActiveThreadTitle(data.thread_title);
      }
      const replyText =
        (data.reply || "").trim() || "I am ready to help with your workspace.";
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: replyText,
          suggestions: Array.isArray(data.suggestions) ? data.suggestions : [],
        },
      ]);
      if (soundEnabled) {
        playChime();
      }
      void loadContext();
    } catch (err) {
      const errMsg =
        err instanceof Error ? err.message : "Could not reach WhatsFlow Assistant.";
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          content: errMsg,
          suggestions: [],
        },
      ]);
    } finally {
      setSending(false);
    }
  }

  function handleCopyReply(id: string | number, txt: string) {
    if (!navigator?.clipboard?.writeText) return;
    void navigator.clipboard.writeText(txt);
    setCopiedId(id);
    setTimeout(() => {
      setCopiedId((cur) => (cur === id ? null : cur));
    }, 1500);
  }

  if (!mounted || hidden || !getOwnerToken()) {
    return null;
  }

  const latestAssistantMsg = [...messages]
    .reverse()
    .find((m) => m.role === "assistant");
  const activeSuggestions =
    messages.length === 0
      ? starters
      : !sending && latestAssistantMsg?.suggestions?.length
      ? latestAssistantMsg.suggestions
      : [];

  return (
    <div className="fixed bottom-[68px] right-3 sm:bottom-16 sm:right-5 z-[95] flex flex-col items-end font-sans">
      {open && (
        <div
          className={`relative mb-3 flex flex-col border rounded-2xl shadow-2xl overflow-hidden transition-all ${
            darkMode
              ? "bg-slate-900 border-slate-700 text-slate-100"
              : "bg-white border-slate-200 text-slate-900"
          } ${
            expanded
              ? "w-[calc(100vw-24px)] sm:w-[460px] h-[580px] max-h-[calc(100dvh-132px)]"
              : "w-[calc(100vw-24px)] sm:w-[390px] h-[510px] max-h-[calc(100dvh-132px)]"
          }`}
        >
          {/* Header */}
          <div className="bg-gradient-to-r from-emerald-950 via-teal-900 to-indigo-900 text-white px-4 py-3 flex items-center justify-between gap-2 shrink-0">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-9 h-9 rounded-xl bg-white/15 border border-white/25 flex items-center justify-center font-black text-xs shrink-0">
                {assistantName.slice(0, 2).toUpperCase()}
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="font-bold text-sm truncate">{assistantName} AI</span>
                  <span className="px-1.5 py-0.5 rounded bg-emerald-500/25 border border-emerald-400/30 text-[10px] font-bold text-emerald-100 whitespace-nowrap">
                    {tierLabel}
                  </span>
                </div>
                <div className="text-[11px] text-emerald-200/90 flex items-center gap-1.5 truncate">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shrink-0" />
                  <span className="truncate">
                    {activeThreadId ? activeThreadTitle : `Signed in as ${displayName}`}
                  </span>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                onClick={() => setConfirmNewOpen(true)}
                title="New conversation"
                className="px-2 py-1 rounded-lg bg-white/12 hover:bg-white/22 border border-white/20 text-[11px] font-bold cursor-pointer"
              >
                + New
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmNewOpen(false);
                  setActiveView((v) => (v === "history" ? "chat" : "history"));
                }}
                title="Past conversations"
                className={`px-2 py-1 rounded-lg border text-[11px] font-bold cursor-pointer ${
                  activeView === "history"
                    ? "bg-white text-emerald-950 border-white"
                    : "bg-white/12 hover:bg-white/22 border-white/20 text-white"
                }`}
              >
                History{threads.length > 0 ? ` (${threads.length})` : ""}
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmNewOpen(false);
                  setActiveView((v) => (v === "settings" ? "chat" : "settings"));
                }}
                title="Assistant settings"
                aria-label="Assistant settings"
                className={`w-7 h-7 rounded-lg border flex items-center justify-center text-xs cursor-pointer ${
                  activeView === "settings"
                    ? "bg-white text-emerald-950 border-white"
                    : "bg-white/12 hover:bg-white/22 border-white/20 text-white"
                }`}
              >
                ⚙
              </button>
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                title={expanded ? "Restore size" : "Expand"}
                className="hidden sm:flex w-7 h-7 rounded-lg bg-white/12 hover:bg-white/22 border border-white/20 items-center justify-center text-xs cursor-pointer"
              >
                {expanded ? "↙" : "↗"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmNewOpen(false);
                  setOpen(false);
                }}
                title="Close chat"
                aria-label="Close chat"
                className="w-7 h-7 rounded-lg bg-white/12 hover:bg-white/22 border border-white/20 flex items-center justify-center text-xs font-bold cursor-pointer"
              >
                ✕
              </button>
            </div>
          </div>

          {/* Focused History View */}
          {activeView === "history" && (
            <div
              className={`flex-1 min-h-0 overflow-y-auto p-4 flex flex-col gap-3 ${
                darkMode ? "bg-slate-950 text-slate-100" : "bg-slate-50 text-slate-900"
              }`}
            >
              <div
                className={`flex items-center justify-between border-b pb-2.5 ${
                  darkMode ? "border-slate-800" : "border-slate-200"
                }`}
              >
                <span
                  className={`text-xs font-extrabold uppercase tracking-wider ${
                    darkMode ? "text-slate-200" : "text-slate-700"
                  }`}
                >
                  Saved Conversations ({threads.length})
                </span>
                <button
                  type="button"
                  onClick={() => setActiveView("chat")}
                  className={`px-2.5 py-1 rounded-lg border text-[11px] font-bold hover:border-emerald-500 cursor-pointer ${
                    darkMode
                      ? "bg-slate-900 border-slate-700 text-slate-200"
                      : "bg-white border-slate-200 text-slate-700"
                  }`}
                >
                  Back to Chat
                </button>
              </div>
              {threads.length === 0 ? (
                <div className="flex-1 flex flex-col items-center justify-center text-center py-8 px-4 gap-3">
                  <div
                    className={`text-xs font-semibold ${
                      darkMode ? "text-slate-300" : "text-slate-600"
                    }`}
                  >
                    No saved conversations yet.
                  </div>
                  <p
                    className={`text-[11px] max-w-[240px] ${
                      darkMode ? "text-slate-400" : "text-slate-500"
                    }`}
                  >
                    Send a message in chat to start building your saved conversation history.
                  </p>
                  <button
                    type="button"
                    onClick={() => setActiveView("chat")}
                    className="px-3.5 py-1.5 rounded-xl bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-bold cursor-pointer"
                  >
                    Go to Chat
                  </button>
                </div>
              ) : (
                <div className="space-y-2">
                  {threads.map((t) => (
                    <div
                      key={t.id}
                      onClick={() => void openThread(t)}
                      className={`p-2.5 rounded-xl border text-left cursor-pointer flex items-center justify-between gap-2 transition ${
                        activeThreadId === t.id
                          ? darkMode
                            ? "bg-emerald-950/50 border-emerald-700"
                            : "bg-emerald-50 border-emerald-400"
                          : darkMode
                          ? "bg-slate-900 border-slate-800 hover:border-emerald-500"
                          : "bg-white border-slate-200 hover:border-emerald-300"
                      }`}
                    >
                      <div className="min-w-0">
                        <div
                          className={`text-xs font-bold truncate ${
                            darkMode ? "text-slate-100" : "text-slate-800"
                          }`}
                        >
                          {t.title}
                        </div>
                        <div
                          className={`text-[10px] ${
                            darkMode ? "text-slate-400" : "text-slate-500"
                          }`}
                        >
                          {t.portal_scope} • {t.message_count} msgs • {formatShortDate(t.updated_at)}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={(ev) => void handleDeleteThread(t.id, ev)}
                        title="Delete conversation"
                        className={`px-2 py-1 rounded text-[10px] font-bold text-rose-500 cursor-pointer shrink-0 ${
                          darkMode ? "hover:bg-rose-950/40" : "hover:bg-rose-50"
                        }`}
                      >
                        Delete
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Focused Settings View */}
          {activeView === "settings" && (
            <div
              className={`flex-1 min-h-0 overflow-y-auto p-4 flex flex-col gap-3 ${
                darkMode ? "bg-slate-950 text-slate-100" : "bg-slate-50 text-slate-900"
              }`}
            >
              <div
                className={`flex items-center justify-between border-b pb-2.5 ${
                  darkMode ? "border-slate-800" : "border-slate-200"
                }`}
              >
                <span
                  className={`text-xs font-extrabold uppercase tracking-wider ${
                    darkMode ? "text-slate-200" : "text-slate-700"
                  }`}
                >
                  Assistant Settings
                </span>
                <button
                  type="button"
                  onClick={() => setActiveView("chat")}
                  className={`px-2.5 py-1 rounded-lg border text-[11px] font-bold hover:border-emerald-500 cursor-pointer ${
                    darkMode
                      ? "bg-slate-900 border-slate-700 text-slate-200"
                      : "bg-white border-slate-200 text-slate-700"
                  }`}
                >
                  Back to Chat
                </button>
              </div>
              <div
                className={`border rounded-2xl p-3.5 flex items-center justify-between gap-3 ${
                  darkMode
                    ? "bg-slate-900 border-slate-800"
                    : "bg-white border-slate-200"
                }`}
              >
                <div>
                  <div
                    className={`text-xs font-bold ${
                      darkMode ? "text-slate-100" : "text-slate-800"
                    }`}
                  >
                    Message Sound
                  </div>
                  <div
                    className={`text-[11px] ${
                      darkMode ? "text-slate-400" : "text-slate-500"
                    }`}
                  >
                    Beep when AI replies
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={soundEnabled}
                  onClick={toggleSound}
                  className={`w-10 h-5.5 rounded-full p-0.5 transition cursor-pointer ${
                    soundEnabled ? "bg-emerald-600" : "bg-slate-400"
                  }`}
                >
                  <span
                    className={`block w-4.5 h-4.5 rounded-full bg-white transition-transform ${
                      soundEnabled ? "translate-x-[18px]" : "translate-x-0"
                    }`}
                  />
                </button>
              </div>
              <div
                className={`border rounded-2xl p-3.5 flex items-center justify-between gap-3 ${
                  darkMode
                    ? "bg-slate-900 border-slate-800"
                    : "bg-white border-slate-200"
                }`}
              >
                <div>
                  <div
                    className={`text-xs font-bold ${
                      darkMode ? "text-slate-100" : "text-slate-800"
                    }`}
                  >
                    Dark Mode
                  </div>
                  <div
                    className={`text-[11px] ${
                      darkMode ? "text-slate-400" : "text-slate-500"
                    }`}
                  >
                    Easy-on-the-eyes dark theme
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={darkMode}
                  onClick={toggleDarkMode}
                  className={`w-10 h-5.5 rounded-full p-0.5 transition cursor-pointer ${
                    darkMode ? "bg-emerald-600" : "bg-slate-400"
                  }`}
                >
                  <span
                    className={`block w-4.5 h-4.5 rounded-full bg-white transition-transform ${
                      darkMode ? "translate-x-[18px]" : "translate-x-0"
                    }`}
                  />
                </button>
              </div>
              <div className="mt-auto pt-2">
                <button
                  type="button"
                  onClick={() => setActiveView("chat")}
                  className="w-full py-2 rounded-xl bg-emerald-800 hover:bg-emerald-900 text-white text-xs font-bold cursor-pointer"
                >
                  Done
                </button>
              </div>
            </div>
          )}

          {/* Messages & Input (Hidden whenever History or Settings is focused) */}
          {activeView === "chat" && (
            <>
              <div
                ref={scrollRef}
                className={`flex-1 min-h-0 overflow-y-auto p-3.5 space-y-3 text-xs leading-relaxed ${
                  darkMode ? "bg-slate-950" : "bg-slate-50"
                }`}
              >
                {loadingThread ? (
                  <div className="text-center text-slate-400 py-8">Loading conversation...</div>
                ) : messages.length === 0 ? (
                  <div
                    className={`border rounded-2xl p-3.5 shadow-xs space-y-2 ${
                      darkMode
                        ? "bg-slate-900 border-slate-800"
                        : "bg-white border-slate-200"
                    }`}
                  >
                    <div
                      className={`text-[11px] font-extrabold ${
                        darkMode ? "text-emerald-300" : "text-emerald-700"
                      }`}
                    >
                      {assistantName} • {tierLabel} Assistant
                    </div>
                    <p className={darkMode ? "text-slate-200" : "text-slate-700"}>
                      Hi <strong>{displayName}</strong>! Ask me to explain any page or setting you have access to, or ask live questions about your WhatsFlow records and connected stores.
                    </p>
                    {!contextLoaded && (
                      <p className="text-[11px] text-slate-400">Syncing your workspace access...</p>
                    )}
                  </div>
                ) : (
                  messages.map((m) => (
                    <div
                      key={m.id}
                      className={`flex flex-col ${
                        m.role === "user" ? "items-end" : "items-start"
                      }`}
                    >
                      <div
                        className={`max-w-[88%] rounded-2xl px-3.5 py-2.5 shadow-xs ${
                          m.role === "user"
                            ? "bg-indigo-600 text-white rounded-br-sm"
                            : darkMode
                            ? "bg-slate-900 text-slate-100 border border-slate-800 rounded-tl-sm"
                            : "bg-white text-slate-800 border border-slate-200 rounded-tl-sm"
                        }`}
                      >
                        {renderFormattedText(m.content, darkMode)}
                        {m.role === "assistant" && (
                          <div
                            className={`mt-2 pt-1.5 border-t flex justify-end ${
                              darkMode ? "border-slate-800" : "border-slate-100"
                            }`}
                          >
                            <button
                              type="button"
                              onClick={() => handleCopyReply(m.id, m.content)}
                              className={`text-[10px] font-bold cursor-pointer ${
                                darkMode
                                  ? "text-slate-400 hover:text-emerald-300"
                                  : "text-slate-500 hover:text-emerald-700"
                              }`}
                            >
                              {copiedId === m.id ? "Copied" : "Copy reply"}
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  ))
                )}

                {sending && (
                  <div
                    className={`inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-2xl rounded-tl-sm border ${
                      darkMode
                        ? "bg-slate-900 border-slate-800"
                        : "bg-white border-slate-200"
                    }`}
                  >
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-bounce" />
                    <span className="w-1.5 h-1.5 rounded-full bg-teal-600 animate-bounce [animation-delay:120ms]" />
                    <span className="w-1.5 h-1.5 rounded-full bg-indigo-600 animate-bounce [animation-delay:240ms]" />
                  </div>
                )}

                {!sending && activeSuggestions.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {activeSuggestions.slice(0, 3).map((q) => (
                      <button
                        key={q}
                        type="button"
                        onClick={() => void sendMessage(q)}
                        className={`text-[11px] font-semibold px-3 py-1.5 rounded-full border cursor-pointer transition shadow-2xs text-left ${
                          darkMode
                            ? "bg-slate-900 border-slate-700 text-slate-200 hover:border-emerald-500 hover:text-emerald-300"
                            : "bg-white border-slate-300 text-slate-700 hover:border-emerald-500 hover:text-emerald-700"
                        }`}
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Input */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendMessage(inputText);
                }}
                className={`p-2.5 border-t flex items-center gap-2 shrink-0 ${
                  darkMode
                    ? "border-slate-800 bg-slate-900"
                    : "border-slate-200 bg-white"
                }`}
              >
                <input
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  placeholder="Ask about this page, users, stores, or sales..."
                  className={`flex-1 min-w-0 h-9 px-3 rounded-xl border text-base sm:text-xs outline-none focus:ring-2 focus:ring-emerald-500 ${
                    darkMode
                      ? "bg-slate-800 border-slate-700 text-white placeholder:text-slate-400"
                      : "bg-slate-50 border-slate-300 text-slate-900 placeholder:text-slate-400"
                  }`}
                />
                <button
                  type="submit"
                  disabled={sending || !inputText.trim()}
                  className="h-9 px-3.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold disabled:opacity-50 cursor-pointer shrink-0"
                >
                  Send
                </button>
              </form>
            </>
          )}

          {/* New Chat Confirmation */}
          {confirmNewOpen && (
            <div
              onClick={() => setConfirmNewOpen(false)}
              className="absolute inset-0 z-20 bg-slate-900/50 backdrop-blur-[1px] flex items-center justify-center p-4"
            >
              <div
                onClick={(ev) => ev.stopPropagation()}
                className={`w-full max-w-[300px] border rounded-2xl p-4 shadow-2xl space-y-3 ${
                  darkMode
                    ? "bg-slate-900 border-slate-700 text-white"
                    : "bg-white border-slate-200 text-slate-900"
                }`}
              >
                <div className="space-y-1">
                  <div
                    className={`text-sm font-extrabold ${
                      darkMode ? "text-white" : "text-slate-900"
                    }`}
                  >
                    Do you want to start a new chat?
                  </div>
                  <p
                    className={`text-xs ${
                      darkMode ? "text-slate-400" : "text-slate-500"
                    }`}
                  >
                    {activeThreadId || threads.length > 0
                      ? "Your previous conversation stays saved in History."
                      : "This clears the current messages and starts fresh."}
                  </p>
                </div>
                <div className="flex items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => setConfirmNewOpen(false)}
                    className={`px-3 py-1.5 rounded-xl border text-xs font-bold cursor-pointer ${
                      darkMode
                        ? "border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={startNewChat}
                    className="px-3.5 py-1.5 rounded-xl bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-bold cursor-pointer"
                  >
                    Yes, Start New
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Floating Toggle Pill */}
      <div className="relative inline-flex items-center">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="bg-gradient-to-r from-emerald-900 via-teal-800 to-indigo-800 hover:from-emerald-800 hover:to-indigo-700 text-white border border-white/25 rounded-full px-4 py-2.5 font-bold text-xs sm:text-sm shadow-xl inline-flex items-center gap-2 cursor-pointer transition"
        >
          <span className="relative inline-flex items-center justify-center">
            <span>💬</span>
            <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-emerald-400 border border-emerald-950 animate-pulse" />
          </span>
          <span>Ask {assistantName} AI</span>
        </button>
        {!open && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setHidden(true);
            }}
            title="Hide assistant until refresh"
            aria-label="Hide assistant"
            className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-200 border border-slate-300 dark:border-slate-600 flex items-center justify-center text-[10px] font-bold shadow cursor-pointer"
          >
            ✕
          </button>
        )}
      </div>
    </div>
  );
}
