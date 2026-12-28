"use client";

import React, { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../lib/auth";
import {
  ConfirmAlertModal,
  ConfirmDialogOptions,
  emitPopupAlert,
  emitToastAlert,
} from "./AlertSystem";
import { ButtonLoader } from "./Loaders";

export interface MessageLogItem {
  id: number;
  sender_phone: string;
  session_label: string;
  role: "user" | "assistant" | string;
  content: string;
  created_at: string | null;
  channel: "whatsapp" | "chatbox" | string;
  message_type: string;
  sender_name: string;
  media_url?: string | null;
  media_name?: string | null;
}

export interface UnresolvedEscalationItem {
  id: number;
  customer_phone: string;
  stage: string;
  stage_label: string;
  question: string;
  summary: string;
  target_phone: string;
  whatsapp_sent: boolean;
  created_at: string | null;
}

interface MessageLogPanelProps {
  listUrl: string;
  deleteUrl: string;
  title?: string;
  subtitle?: string;
}

const DATE_RANGES = [
  { key: "today", label: "Today" },
  { key: "yesterday", label: "Yesterday" },
  { key: "last_7_days", label: "Past 7 Days" },
  { key: "last_14_days", label: "Past 2 Weeks" },
  { key: "all", label: "All Time" },
] as const;

const MSG_TYPES = [
  { key: "all", label: "All Types" },
  { key: "text", label: "Text" },
  { key: "voice", label: "Voice Note" },
  { key: "image", label: "Image" },
  { key: "document", label: "Document" },
  { key: "sticker", label: "Sticker" },
] as const;

function formatLogTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function previewText(text: string, maxLen = 88): string {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen)}...`;
}

function typeBadgeClass(mtype: string): string {
  const t = (mtype || "text").toLowerCase();
  if (t === "voice") return "bg-purple-100 text-purple-800 dark:bg-purple-900/40 dark:text-purple-200";
  if (t === "image") return "bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200";
  if (t === "document") return "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200";
  if (t === "sticker") return "bg-pink-100 text-pink-800 dark:bg-pink-900/40 dark:text-pink-200";
  return "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200";
}

function csvCell(val: unknown): string {
  const s = String(val ?? "").replace(/\r?\n/g, " ");
  return `"${s.replace(/"/g, '""')}"`;
}

export default function MessageLogPanel({
  listUrl,
  deleteUrl,
  title = "Message Log",
  subtitle = "Review incoming WhatsApp messages, Web Chatbox inquiries, and unresolved escalations.",
}: MessageLogPanelProps) {
  const [subTab, setSubTab] = useState<"whatsapp" | "chatbox" | "escalations">("whatsapp");
  const [dateRange, setDateRange] = useState<string>("last_14_days");
  const [messageType, setMessageType] = useState<string>("all");
  const [search, setSearch] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");

  const [items, setItems] = useState<MessageLogItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [deleting, setDeleting] = useState<boolean>(false);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogOptions | null>(null);

  const [detailItem, setDetailItem] = useState<MessageLogItem | null>(null);
  const [teachOpen, setTeachOpen] = useState<boolean>(false);
  const [teachQuestion, setTeachQuestion] = useState<string>("");
  const [teachAnswer, setTeachAnswer] = useState<string>("");
  const [savingTeach, setSavingTeach] = useState<boolean>(false);

  const [escalations, setEscalations] = useState<UnresolvedEscalationItem[]>([]);
  const [loadingEsc, setLoadingEsc] = useState<boolean>(false);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 280);
    return () => clearTimeout(t);
  }, [search]);

  const loadEscalations = useCallback(async () => {
    if (!listUrl) return;
    setLoadingEsc(true);
    try {
      const res = await apiFetch(`${listUrl}/escalations`);
      const data = await res.json().catch(() => ({}));
      if (res.ok) setEscalations(Array.isArray(data.items) ? data.items : []);
    } catch {
      // silent background count refresh
    } finally {
      setLoadingEsc(false);
    }
  }, [listUrl]);

  const loadLogs = useCallback(async () => {
    if (!listUrl || subTab === "escalations") return;
    setLoading(true);
    try {
      const qs = new URLSearchParams({
        channel: subTab,
        date_range: dateRange,
        message_type: subTab === "whatsapp" ? messageType : "all",
        search: debouncedSearch,
        limit: "150",
      });
      const sep = listUrl.includes("?") ? "&" : "?";
      const res = await apiFetch(`${listUrl}${sep}${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not load message logs.");
      setItems(Array.isArray(data.items) ? data.items : []);
      setTotal(Number(data.total || 0));
      setSelectedIds([]);
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Message Log Error",
        message: err instanceof Error ? err.message : "Failed to load message logs.",
      });
    } finally {
      setLoading(false);
    }
  }, [listUrl, subTab, dateRange, messageType, debouncedSearch]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  useEffect(() => {
    void loadEscalations();
  }, [loadEscalations]);

  function openMessageModal(item: MessageLogItem) {
    setDetailItem(item);
    setTeachOpen(false);
    setTeachQuestion(item.role === "user" ? item.content : "");
    setTeachAnswer(item.role === "assistant" ? item.content : "");
  }

  async function performDelete(ids: number[]) {
    if (!ids.length || deleting) return;
    setDeleting(true);
    try {
      const res = await apiFetch(deleteUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_ids: ids }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not delete message logs.");
      const idSet = new Set(ids);
      setItems((prev) => prev.filter((item) => !idSet.has(item.id)));
      setTotal((prev) => Math.max(0, prev - Number(data.deleted_count || ids.length)));
      setSelectedIds((prev) => prev.filter((id) => !idSet.has(id)));
      if (detailItem && idSet.has(detailItem.id)) setDetailItem(null);
      emitToastAlert({
        variant: "success",
        title: "Deleted",
        message: `Removed ${data.deleted_count || ids.length} message log(s) and cleaned attached media.`,
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Delete Failed",
        message: err instanceof Error ? err.message : "Could not delete selected messages.",
      });
    } finally {
      setDeleting(false);
    }
  }

  function requestDelete(ids: number[], label: string) {
    if (!ids.length) return;
    setConfirmDialog({
      variant: "danger",
      title: ids.length === 1 ? "Delete Message Log?" : `Delete ${ids.length} Message Logs?`,
      message: `Are you sure you want to remove ${label}? Any attached audio or image on Cloudinary will also be removed.`,
      confirmLabel: ids.length === 1 ? "Delete Message" : `Delete ${ids.length} Messages`,
      onConfirm: async () => {
        await performDelete(ids);
      },
    });
  }

  async function handleTeachAiSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!teachQuestion.trim() || !teachAnswer.trim() || savingTeach) return;
    setSavingTeach(true);
    try {
      const res = await apiFetch(`${listUrl}/teach`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: teachQuestion.trim(),
          better_answer: teachAnswer.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not save AI training answer.");
      setTeachOpen(false);
      emitToastAlert({
        variant: "success",
        title: "AI Trained",
        message: "Saved improved answer directly into this workspace's Knowledge Base.",
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Teach AI Failed",
        message: err instanceof Error ? err.message : "Failed saving answer.",
      });
    } finally {
      setSavingTeach(false);
    }
  }

  async function handleResolveEscalation(escId: number) {
    try {
      const res = await apiFetch(`${listUrl}/escalations/${escId}/resolve`, { method: "POST" });
      if (!res.ok) throw new Error("Failed resolving escalation.");
      setEscalations((prev) => prev.filter((e) => e.id !== escId));
      emitToastAlert({ variant: "success", title: "Resolved", message: "Escalation marked as resolved." });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Action Failed",
        message: err instanceof Error ? err.message : "Could not resolve escalation.",
      });
    }
  }

  async function handleDeleteEscalation(escId: number) {
    try {
      const res = await apiFetch(`${listUrl}/escalations/${escId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed deleting escalation.");
      setEscalations((prev) => prev.filter((e) => e.id !== escId));
      emitToastAlert({ variant: "success", title: "Deleted", message: "Escalation deleted." });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Delete Failed",
        message: err instanceof Error ? err.message : "Could not delete escalation.",
      });
    }
  }

  function handleExportCsv() {
    if (!items.length) return;
    const headers = [
      "ID",
      "Channel",
      "Sender Name",
      "Phone / Session",
      "Role",
      "Message Type",
      "Message Content",
      "Media URL",
      "Timestamp",
    ];
    const rows = items.map((it) => [
      csvCell(it.id),
      csvCell(it.channel),
      csvCell(it.sender_name),
      csvCell(it.sender_phone || it.session_label),
      csvCell(it.role),
      csvCell(it.message_type),
      csvCell(it.content),
      csvCell(it.media_url || ""),
      csvCell(it.created_at || ""),
    ]);
    const csv = [headers.join(","), ...rows.map((r) => r.join(","))].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `whatsflow_logs_${subTab}_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const allSelected = items.length > 0 && selectedIds.length === items.length;
  function toggleSelectAll() {
    if (allSelected) setSelectedIds([]);
    else setSelectedIds(items.map((i) => i.id));
  }
  function toggleOne(id: number) {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm sm:text-base font-extrabold text-gray-900 dark:text-white">{title}</h2>
          <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {subTab !== "escalations" && (
            <>
              <span className="px-2.5 py-1 rounded-full bg-gray-100 dark:bg-slate-800 text-[11px] font-bold text-gray-700 dark:text-slate-200">
                {total} {total === 1 ? "message" : "messages"}
              </span>
              <button
                type="button"
                disabled={items.length === 0}
                onClick={handleExportCsv}
                className="px-3 py-1.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300 text-xs font-bold cursor-pointer disabled:opacity-50"
              >
                Export CSV
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => {
              if (subTab === "escalations") void loadEscalations();
              else void loadLogs();
            }}
            disabled={loading || loadingEsc}
            className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-xs font-bold text-gray-700 dark:text-slate-200 cursor-pointer disabled:opacity-60"
          >
            {loading || loadingEsc ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {/* CHANNEL / ESCALATIONS SUB-TABS */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-100 dark:border-slate-800 pb-3">
        <div className="inline-flex flex-wrap rounded-xl bg-gray-100 dark:bg-slate-800 p-1 gap-1">
          <button
            type="button"
            onClick={() => setSubTab("whatsapp")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-extrabold transition cursor-pointer ${
              subTab === "whatsapp"
                ? "bg-emerald-600 text-white shadow-sm"
                : "text-gray-600 dark:text-slate-300 hover:text-gray-900 dark:hover:text-white"
            }`}
          >
            WhatsApp Messages
          </button>
          <button
            type="button"
            onClick={() => setSubTab("chatbox")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-extrabold transition cursor-pointer ${
              subTab === "chatbox"
                ? "bg-indigo-600 text-white shadow-sm"
                : "text-gray-600 dark:text-slate-300 hover:text-gray-900 dark:hover:text-white"
            }`}
          >
            Chatbox Inquiries
          </button>
          <button
            type="button"
            onClick={() => setSubTab("escalations")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-extrabold transition cursor-pointer inline-flex items-center gap-1.5 ${
              subTab === "escalations"
                ? "bg-amber-600 text-white shadow-sm"
                : "text-gray-600 dark:text-slate-300 hover:text-gray-900 dark:hover:text-white"
            }`}
          >
            <span>Unresolved Escalations</span>
            {escalations.length > 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-amber-300 text-amber-950">
                {escalations.length}
              </span>
            )}
          </button>
        </div>

        {subTab !== "escalations" && selectedIds.length > 0 && (
          <button
            type="button"
            disabled={deleting}
            onClick={() => requestDelete(selectedIds, `${selectedIds.length} selected message(s)`)}
            className="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
          >
            <ButtonLoader
              busy={deleting}
              busyText="Deleting..."
              idleText={`Delete Selected (${selectedIds.length})`}
            />
          </button>
        )}
      </div>

      {subTab === "escalations" ? (
        loadingEsc && escalations.length === 0 ? (
          <div className="py-10 text-center text-xs font-semibold text-gray-500 dark:text-slate-400">
            Loading unresolved escalations...
          </div>
        ) : escalations.length === 0 ? (
          <div className="py-10 text-center rounded-2xl border border-dashed border-gray-200 dark:border-slate-800 text-xs text-gray-500 dark:text-slate-400">
            No unresolved escalations right now.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-gray-200 dark:border-slate-800">
            <table className="w-full text-left text-xs">
              <thead className="bg-gray-50 dark:bg-slate-800/80 text-[11px] font-bold uppercase text-gray-500 dark:text-slate-400">
                <tr>
                  <th className="py-2.5 px-3">Customer / Contact</th>
                  <th className="py-2.5 px-3">Stage</th>
                  <th className="py-2.5 px-3">Question &amp; Summary</th>
                  <th className="py-2.5 px-3 whitespace-nowrap">Time</th>
                  <th className="py-2.5 px-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                {escalations.map((esc) => (
                  <tr key={esc.id} className="hover:bg-gray-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-2.5 px-3 align-top font-mono font-bold text-gray-900 dark:text-white">
                      {esc.customer_phone}
                    </td>
                    <td className="py-2.5 px-3 align-top whitespace-nowrap">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200">
                        {esc.stage_label || esc.stage}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 align-top max-w-md space-y-1">
                      {esc.question && (
                        <div className="font-semibold text-gray-900 dark:text-slate-100">{esc.question}</div>
                      )}
                      {esc.summary && (
                        <div className="text-[11px] text-gray-500 dark:text-slate-400">{esc.summary}</div>
                      )}
                    </td>
                    <td className="py-2.5 px-3 align-top whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400">
                      {formatLogTime(esc.created_at)}
                    </td>
                    <td className="py-2.5 px-3 align-top text-right whitespace-nowrap space-x-1.5">
                      <button
                        type="button"
                        onClick={() => void handleResolveEscalation(esc.id)}
                        className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300 text-[11px] font-bold cursor-pointer"
                      >
                        Mark Resolved
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setConfirmDialog({
                            variant: "danger",
                            title: "Delete Escalation?",
                            message: "Remove this escalation entry permanently?",
                            confirmLabel: "Delete",
                            onConfirm: async () => handleDeleteEscalation(esc.id),
                          })
                        }
                        className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/30 text-rose-600 dark:text-rose-300 text-[11px] font-bold cursor-pointer"
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      ) : (
        <>
          {/* DATE FILTERS, MESSAGE TYPE & SEARCH */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {DATE_RANGES.map((dr) => (
                <button
                  key={dr.key}
                  type="button"
                  onClick={() => setDateRange(dr.key)}
                  className={`px-3 py-1.5 rounded-xl text-[11px] font-bold transition cursor-pointer ${
                    dateRange === dr.key
                      ? "bg-slate-900 dark:bg-white text-white dark:text-slate-900"
                      : "bg-gray-100 dark:bg-slate-800 text-gray-600 dark:text-slate-300 hover:bg-gray-200 dark:hover:bg-slate-700"
                  }`}
                >
                  {dr.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
              {subTab === "whatsapp" && (
                <select
                  value={messageType}
                  onChange={(e) => setMessageType(e.target.value)}
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs font-semibold text-gray-800 dark:text-slate-100"
                >
                  {MSG_TYPES.map((mt) => (
                    <option key={mt.key} value={mt.key}>
                      {mt.label}
                    </option>
                  ))}
                </select>
              )}
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={
                  subTab === "whatsapp"
                    ? "Search sender, phone, or message..."
                    : "Search chatbox inquiries..."
                }
                className="flex-1 sm:w-64 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs text-gray-900 dark:text-white"
              />
            </div>
          </div>

          {loading && items.length === 0 ? (
            <div className="py-10 text-center text-xs font-semibold text-gray-500 dark:text-slate-400">
              Loading {subTab === "whatsapp" ? "WhatsApp" : "Chatbox"} messages...
            </div>
          ) : items.length === 0 ? (
            <div className="py-10 text-center rounded-2xl border border-dashed border-gray-200 dark:border-slate-800 text-xs text-gray-500 dark:text-slate-400">
              No {subTab === "whatsapp" ? "WhatsApp messages" : "Chatbox inquiries"} found for this filter.
            </div>
          ) : (
            <>
              {/* DESKTOP COMPACT TABLE */}
              <div className="hidden md:block overflow-x-auto rounded-xl border border-gray-200 dark:border-slate-800">
                <table className="w-full text-left text-xs">
                  <thead className="bg-gray-50 dark:bg-slate-800/80 text-[11px] font-bold uppercase text-gray-500 dark:text-slate-400">
                    <tr>
                      <th className="py-2.5 px-3 w-8">
                        <input
                          type="checkbox"
                          checked={allSelected}
                          onChange={toggleSelectAll}
                          className="rounded"
                        />
                      </th>
                      <th className="py-2.5 px-3">
                        {subTab === "whatsapp" ? "Sender" : "Timeline / Visitor"}
                      </th>
                      <th className="py-2.5 px-3">Type</th>
                      <th className="py-2.5 px-3">Message Preview (Click to View)</th>
                      <th className="py-2.5 px-3 whitespace-nowrap">Time</th>
                      <th className="py-2.5 px-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                    {items.map((item) => {
                      const checked = selectedIds.includes(item.id);
                      const isUser = item.role === "user";
                      return (
                        <tr
                          key={item.id}
                          onClick={() => openMessageModal(item)}
                          className={`cursor-pointer transition ${
                            checked
                              ? "bg-indigo-50/50 dark:bg-indigo-950/20"
                              : "hover:bg-gray-50/80 dark:hover:bg-slate-800/50"
                          }`}
                        >
                          <td
                            className="py-2.5 px-3 align-middle"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleOne(item.id)}
                              className="rounded"
                            />
                          </td>
                          <td className="py-2.5 px-3 align-middle min-w-[150px]">
                            <div className="font-bold text-gray-900 dark:text-white">
                              {item.sender_name}
                            </div>
                            {subTab === "whatsapp" && item.sender_phone ? (
                              <div className="text-[11px] text-gray-500 dark:text-slate-400 font-mono">
                                {item.sender_phone}
                              </div>
                            ) : item.session_label ? (
                              <div className="text-[10px] text-gray-400 dark:text-slate-500 font-mono">
                                Session {item.session_label}
                              </div>
                            ) : null}
                          </td>
                          <td className="py-2.5 px-3 align-middle whitespace-nowrap">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`px-2 py-0.5 rounded-full text-[10px] font-extrabold ${
                                  isUser
                                    ? "bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200"
                                    : "bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-200"
                                }`}
                              >
                                {isUser ? "Incoming" : "AI Reply"}
                              </span>
                              <span
                                className={`px-2 py-0.5 rounded-full text-[10px] font-bold capitalize ${typeBadgeClass(
                                  item.message_type
                                )}`}
                              >
                                {item.message_type === "voice" ? "Voice Note" : item.message_type}
                              </span>
                            </div>
                          </td>
                          <td className="py-2.5 px-3 align-middle max-w-md">
                            <div className="truncate text-gray-800 dark:text-slate-200">
                              {previewText(item.content)}
                            </div>
                          </td>
                          <td className="py-2.5 px-3 align-middle whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400">
                            {formatLogTime(item.created_at)}
                          </td>
                          <td
                            className="py-2.5 px-3 align-middle text-right whitespace-nowrap space-x-1.5"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              onClick={() => openMessageModal(item)}
                              className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/30 text-indigo-700 dark:text-indigo-300 text-[11px] font-bold cursor-pointer"
                            >
                              View
                            </button>
                            <button
                              type="button"
                              disabled={deleting}
                              onClick={() => requestDelete([item.id], "this message log")}
                              className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/30 text-rose-600 dark:text-rose-300 text-[11px] font-bold cursor-pointer disabled:opacity-60"
                            >
                              Delete
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* MOBILE CARDS */}
              <div className="md:hidden space-y-2.5">
                <div className="flex items-center justify-between px-1 text-[11px] font-bold text-gray-600 dark:text-slate-300">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={allSelected}
                      onChange={toggleSelectAll}
                      className="rounded"
                    />
                    <span>Select All ({items.length})</span>
                  </label>
                </div>
                {items.map((item) => {
                  const checked = selectedIds.includes(item.id);
                  const isUser = item.role === "user";
                  return (
                    <div
                      key={item.id}
                      onClick={() => openMessageModal(item)}
                      className={`rounded-xl border p-3 space-y-2 cursor-pointer ${
                        checked
                          ? "border-indigo-400 bg-indigo-50/40 dark:bg-indigo-950/20"
                          : "border-gray-200 dark:border-slate-800 bg-gray-50/50 dark:bg-slate-800/30"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <label
                          className="flex items-start gap-2 min-w-0 cursor-pointer"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleOne(item.id)}
                            className="rounded mt-0.5 shrink-0"
                          />
                          <div className="min-w-0">
                            <div className="text-xs font-extrabold text-gray-900 dark:text-white truncate">
                              {item.sender_name}
                            </div>
                            {subTab === "whatsapp" && item.sender_phone ? (
                              <div className="text-[11px] text-gray-500 dark:text-slate-400 font-mono">
                                {item.sender_phone}
                              </div>
                            ) : item.session_label ? (
                              <div className="text-[10px] text-gray-400 font-mono">
                                Session {item.session_label}
                              </div>
                            ) : null}
                          </div>
                        </label>
                        <button
                          type="button"
                          disabled={deleting}
                          onClick={(e) => {
                            e.stopPropagation();
                            requestDelete([item.id], "this message log");
                          }}
                          className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/30 text-rose-600 dark:text-rose-300 text-[11px] font-bold shrink-0 cursor-pointer"
                        >
                          Delete
                        </button>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-extrabold ${
                            isUser
                              ? "bg-slate-200 text-slate-800 dark:bg-slate-700 dark:text-slate-200"
                              : "bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-200"
                          }`}
                        >
                          {isUser ? "Incoming" : "AI Reply"}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-bold capitalize ${typeBadgeClass(
                            item.message_type
                          )}`}
                        >
                          {item.message_type === "voice" ? "Voice Note" : item.message_type}
                        </span>
                        <span className="text-[10px] text-gray-500 dark:text-slate-400 ml-auto">
                          {formatLogTime(item.created_at)}
                        </span>
                      </div>
                      <p className="text-xs text-gray-800 dark:text-slate-200 line-clamp-2 leading-relaxed">
                        {previewText(item.content, 120)}
                      </p>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </>
      )}

      {/* MESSAGE DETAILS MODAL */}
      {detailItem && (
        <div
          className="fixed inset-0 z-50 bg-black/55 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setDetailItem(null)}
        >
          <div
            className="w-full max-w-lg rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 shadow-2xl p-5 space-y-4 max-h-[90vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3 border-b border-gray-100 dark:border-slate-800 pb-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                    {detailItem.sender_name}
                  </h3>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold capitalize ${typeBadgeClass(
                      detailItem.message_type
                    )}`}
                  >
                    {detailItem.message_type === "voice" ? "Voice Note" : detailItem.message_type}
                  </span>
                </div>
                <div className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5">
                  {detailItem.sender_phone || `Session ${detailItem.session_label}`} &middot;{" "}
                  {formatLogTime(detailItem.created_at)}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setDetailItem(null)}
                className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-lg font-bold px-1.5 cursor-pointer"
              >
                &times;
              </button>
            </div>

            {detailItem.media_url && detailItem.message_type === "voice" && (
              <div className="rounded-xl bg-purple-50 dark:bg-purple-950/30 border border-purple-200 dark:border-purple-800 p-3 space-y-1.5">
                <div className="text-[11px] font-extrabold text-purple-900 dark:text-purple-200">
                  Play Voice Note
                </div>
                <audio controls src={detailItem.media_url} className="w-full h-9" />
              </div>
            )}

            {detailItem.media_url && detailItem.message_type === "image" && (
              <div className="rounded-xl bg-sky-50 dark:bg-sky-950/30 border border-sky-200 dark:border-sky-800 p-3 space-y-2">
                <div className="text-[11px] font-extrabold text-sky-900 dark:text-sky-200">
                  Uploaded Image {detailItem.media_name ? `(${detailItem.media_name})` : ""}
                </div>
                <img
                  src={detailItem.media_url}
                  alt={detailItem.media_name || "Uploaded product"}
                  className="max-h-60 rounded-xl border border-gray-200 dark:border-slate-700 object-contain"
                />
              </div>
            )}

            {detailItem.media_url &&
              detailItem.message_type !== "voice" &&
              detailItem.message_type !== "image" && (
                <div className="rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 p-3 flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-amber-900 dark:text-amber-200 truncate">
                    {detailItem.media_name || "Attached File"}
                  </span>
                  <a
                    href={detailItem.media_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="px-3 py-1 rounded-lg bg-amber-600 text-white text-[11px] font-bold shrink-0"
                  >
                    Open File
                  </a>
                </div>
              )}

            <div className="rounded-xl bg-gray-50 dark:bg-slate-800/70 border border-gray-200 dark:border-slate-700 p-3.5 text-xs text-gray-800 dark:text-slate-100 whitespace-pre-wrap break-words leading-relaxed">
              {detailItem.content}
            </div>

            {teachOpen && (
              <form
                onSubmit={handleTeachAiSubmit}
                className="rounded-xl border border-indigo-200 dark:border-indigo-800 bg-indigo-50/50 dark:bg-indigo-950/20 p-3.5 space-y-2.5"
              >
                <div className="text-xs font-extrabold text-indigo-900 dark:text-indigo-200">
                  Teach AI Better Answer (Saves to Knowledge Base)
                </div>
                <input
                  required
                  value={teachQuestion}
                  onChange={(e) => setTeachQuestion(e.target.value)}
                  placeholder="Customer question..."
                  className="w-full bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <textarea
                  required
                  rows={3}
                  value={teachAnswer}
                  onChange={(e) => setTeachAnswer(e.target.value)}
                  placeholder="Write the exact official answer the AI should give next time..."
                  className="w-full bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setTeachOpen(false)}
                    className="px-3 py-1.5 rounded-xl bg-gray-200 dark:bg-slate-700 text-xs font-bold cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={savingTeach}
                    className="px-3.5 py-1.5 rounded-xl bg-indigo-600 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                  >
                    <ButtonLoader busy={savingTeach} busyText="Saving..." idleText="Save to AI Brain" />
                  </button>
                </div>
              </form>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-gray-100 dark:border-slate-800">
              <button
                type="button"
                onClick={() => setTeachOpen((prev) => !prev)}
                className="px-3.5 py-2 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 text-indigo-700 dark:text-indigo-300 text-xs font-extrabold cursor-pointer"
              >
                {teachOpen ? "Hide Teach AI" : "Teach AI Better Answer"}
              </button>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => requestDelete([detailItem.id], "this message log")}
                  className="px-3.5 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                >
                  Delete Log
                </button>
                <button
                  type="button"
                  onClick={() => setDetailItem(null)}
                  className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 text-xs font-bold cursor-pointer"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      <ConfirmAlertModal
        dialog={confirmDialog}
        busy={deleting}
        onClose={() => setConfirmDialog(null)}
        onConfirm={async () => {
          if (!confirmDialog) return;
          await confirmDialog.onConfirm();
          setConfirmDialog(null);
        }}
      />
    </div>
  );
}
