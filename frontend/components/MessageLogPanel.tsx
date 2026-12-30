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
import ExportModal from "./ExportModal";
import type { ExportDataset } from "../lib/exportUtils";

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
  business_id?: number | null;
  workspace_name?: string;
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
  business_id?: number | null;
  workspace_name?: string;
}

export interface WorkspaceScopeOption {
  id: number;
  name: string;
  kind: string;
  partner_slug?: string;
}

interface MessageLogPanelProps {
  listUrl: string;
  deleteUrl: string;
  title?: string;
  subtitle?: string;
  showWorkspaceFilter?: boolean;
  canExport?: boolean;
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

export default function MessageLogPanel({
  listUrl,
  deleteUrl,
  title = "Message Log",
  subtitle = "Review incoming WhatsApp messages, Web Chatbox inquiries, and unresolved escalations.",
  showWorkspaceFilter = false,
  canExport = true,
}: MessageLogPanelProps) {
  const [subTab, setSubTab] = useState<"whatsapp" | "chatbox" | "escalations">("whatsapp");
  const [dateRange, setDateRange] = useState<string>("today");
  const [messageType, setMessageType] = useState<string>("all");
  const [search, setSearch] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");
  const [scope, setScope] = useState<string>("all");
  const [workspaces, setWorkspaces] = useState<WorkspaceScopeOption[]>([]);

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
  const [selectedEscIds, setSelectedEscIds] = useState<number[]>([]);
  const [escBusy, setEscBusy] = useState<boolean>(false);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 280);
    return () => clearTimeout(t);
  }, [search]);

  const withScopeQuery = useCallback(
    (baseUrl: string, extra?: Record<string, string>) => {
      const qs = new URLSearchParams(extra || {});
      if (showWorkspaceFilter) qs.set("scope", scope);
      const qStr = qs.toString();
      if (!qStr) return baseUrl;
      return `${baseUrl}${baseUrl.includes("?") ? "&" : "?"}${qStr}`;
    },
    [showWorkspaceFilter, scope]
  );

  const loadEscalations = useCallback(async () => {
    if (!listUrl) return;
    setLoadingEsc(true);
    try {
      const res = await apiFetch(withScopeQuery(`${listUrl}/escalations`));
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setEscalations(Array.isArray(data.items) ? data.items : []);
        setSelectedEscIds([]);
      }
    } catch {
      // silent background count refresh
    } finally {
      setLoadingEsc(false);
    }
  }, [listUrl, withScopeQuery]);

  const loadLogs = useCallback(async () => {
    if (!listUrl || subTab === "escalations") return;
    setLoading(true);
    try {
      const res = await apiFetch(
        withScopeQuery(listUrl, {
          channel: subTab,
          date_range: dateRange,
          message_type: subTab === "whatsapp" ? messageType : "all",
          search: debouncedSearch,
          limit: "150",
        })
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not load message logs.");
      setItems(Array.isArray(data.items) ? data.items : []);
      setTotal(Number(data.total || 0));
      if (Array.isArray(data.workspaces)) setWorkspaces(data.workspaces);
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
  }, [listUrl, subTab, dateRange, messageType, debouncedSearch, withScopeQuery]);

  const handleRefreshAll = useCallback(() => {
    void loadEscalations();
    if (subTab !== "escalations") void loadLogs();
  }, [loadEscalations, loadLogs, subTab]);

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
      const res = await apiFetch(withScopeQuery(deleteUrl), {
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
          business_id: detailItem?.business_id || undefined,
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
      const res = await apiFetch(withScopeQuery(`${listUrl}/escalations/${escId}/resolve`), { method: "POST" });
      if (!res.ok) throw new Error("Failed resolving escalation.");
      setEscalations((prev) => prev.filter((e) => e.id !== escId));
      setSelectedEscIds((prev) => prev.filter((id) => id !== escId));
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
      const res = await apiFetch(withScopeQuery(`${listUrl}/escalations/${escId}`), { method: "DELETE" });
      if (!res.ok) throw new Error("Failed deleting escalation.");
      setEscalations((prev) => prev.filter((e) => e.id !== escId));
      setSelectedEscIds((prev) => prev.filter((id) => id !== escId));
      emitToastAlert({ variant: "success", title: "Deleted", message: "Escalation deleted." });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Delete Failed",
        message: err instanceof Error ? err.message : "Could not delete escalation.",
      });
    }
  }

  async function handleBulkEscalations(
    action: "resolve" | "delete",
    ids: number[],
    allUnresolved: boolean
  ) {
    if (escBusy) return;
    setEscBusy(true);
    try {
      const res = await apiFetch(withScopeQuery(`${listUrl}/escalations/bulk`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          escalation_ids: ids,
          all_unresolved: allUnresolved,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Could not ${action} escalations.`);
      if (allUnresolved) {
        setEscalations([]);
        setSelectedEscIds([]);
      } else {
        const idSet = new Set(ids);
        setEscalations((prev) => prev.filter((e) => !idSet.has(e.id)));
        setSelectedEscIds((prev) => prev.filter((id) => !idSet.has(id)));
      }
      const affected = Number(data.affected_count || (allUnresolved ? escalations.length : ids.length));
      emitToastAlert({
        variant: "success",
        title: action === "resolve" ? "Escalations Resolved" : "Escalations Deleted",
        message: `${action === "resolve" ? "Marked" : "Deleted"} ${affected} escalation(s).`,
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Bulk Action Failed",
        message: err instanceof Error ? err.message : "Could not complete bulk escalation action.",
      });
    } finally {
      setEscBusy(false);
    }
  }

  function openExportModal() {
    if (subTab === "escalations") {
      if (!escalations.length) return;
      setExportDataset({
        title: "Unresolved Escalations",
        subtitle: title,
        filenameBase: "whatsflow_unresolved_escalations",
        sheetName: "Escalations",
        rows: escalations,
        columns: [
          { header: "ID", accessor: (e: UnresolvedEscalationItem) => `#${e.id}`, width: 6 },
          ...(showWorkspaceFilter
            ? [{ header: "Workspace", accessor: (e: UnresolvedEscalationItem) => e.workspace_name || "", width: 16 }]
            : []),
          { header: "Customer Phone", accessor: (e: UnresolvedEscalationItem) => e.customer_phone, width: 15 },
          { header: "Stage", accessor: (e: UnresolvedEscalationItem) => e.stage_label || e.stage, width: 14 },
          { header: "Question", accessor: (e: UnresolvedEscalationItem) => e.question || "", width: 28 },
          { header: "Summary", accessor: (e: UnresolvedEscalationItem) => e.summary || "", width: 32 },
          { header: "Target Phone", accessor: (e: UnresolvedEscalationItem) => e.target_phone || "", width: 15 },
          { header: "WhatsApp Sent", accessor: (e: UnresolvedEscalationItem) => e.whatsapp_sent, width: 10 },
          { header: "Created At", accessor: (e: UnresolvedEscalationItem) => formatLogTime(e.created_at), width: 18 },
        ],
      });
      return;
    }
    if (!items.length) return;
    setExportDataset({
      title: subTab === "whatsapp" ? "WhatsApp Message Log" : "Web Chatbox Inquiries",
      subtitle: title,
      filenameBase: `whatsflow_logs_${subTab}`,
      sheetName: subTab === "whatsapp" ? "WhatsApp Logs" : "Chatbox Logs",
      rows: items,
      columns: [
        { header: "ID", accessor: (it: MessageLogItem) => `#${it.id}`, width: 6 },
        ...(showWorkspaceFilter
          ? [{ header: "Workspace", accessor: (it: MessageLogItem) => it.workspace_name || "", width: 16 }]
          : []),
        { header: "Channel", accessor: (it: MessageLogItem) => it.channel, width: 10 },
        { header: "Sender Name", accessor: (it: MessageLogItem) => it.sender_name || "Visitor", width: 16 },
        { header: "Phone / Session", accessor: (it: MessageLogItem) => it.sender_phone || it.session_label, width: 16 },
        { header: "Role", accessor: (it: MessageLogItem) => it.role, width: 10 },
        { header: "Type", accessor: (it: MessageLogItem) => it.message_type, width: 10 },
        { header: "Message Content", accessor: (it: MessageLogItem) => it.content, width: 36 },
        { header: "Media URL", accessor: (it: MessageLogItem) => it.media_url || "", width: 24 },
        { header: "Timestamp", accessor: (it: MessageLogItem) => formatLogTime(it.created_at), width: 18 },
      ],
    });
  }

  const allSelected = items.length > 0 && selectedIds.length === items.length;
  function toggleSelectAll() {
    if (allSelected) setSelectedIds([]);
    else setSelectedIds(items.map((i) => i.id));
  }
  function toggleOne(id: number) {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  const allEscSelected = escalations.length > 0 && selectedEscIds.length === escalations.length;
  function toggleSelectAllEsc() {
    if (allEscSelected) setSelectedEscIds([]);
    else setSelectedEscIds(escalations.map((e) => e.id));
  }
  function toggleOneEsc(id: number) {
    setSelectedEscIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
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
            <span className="px-2.5 py-1 rounded-full bg-gray-100 dark:bg-slate-800 text-[11px] font-bold text-gray-700 dark:text-slate-200">
              {total} {total === 1 ? "message" : "messages"}
            </span>
          )}
          <button
            type="button"
            disabled={!canExport || (subTab === "escalations" ? escalations.length === 0 : items.length === 0)}
            title={!canExport ? "Upgrade your WhatsFlow plan to export logs" : undefined}
            onClick={openExportModal}
            className="px-3 py-1.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300 text-xs font-bold cursor-pointer disabled:opacity-50"
          >
            {canExport ? "Export" : "Export (Upgrade Plan)"}
          </button>
          <button
            type="button"
            onClick={handleRefreshAll}
            disabled={loading || loadingEsc}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800 hover:bg-indigo-100 dark:hover:bg-indigo-900/50 text-xs font-extrabold text-indigo-700 dark:text-indigo-300 cursor-pointer disabled:opacity-60"
          >
            <svg
              className={`w-3.5 h-3.5 ${loading || loadingEsc ? "animate-spin" : ""}`}
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
              />
            </svg>
            <span>{loading || loadingEsc ? "Refreshing..." : "Refresh Table"}</span>
          </button>
        </div>
      </div>

      {/* CHANNEL / ESCALATIONS SUB-TABS & WORKSPACE FILTER */}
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

        <div className="flex flex-wrap items-center gap-2">
          {showWorkspaceFilter && (
            <select
              value={scope}
              onChange={(e) => {
                setScope(e.target.value);
                setSelectedIds([]);
                setSelectedEscIds([]);
              }}
              aria-label="Filter by workspace"
              className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs font-bold text-gray-800 dark:text-slate-100 max-w-[230px]"
            >
              <option value="all">All Workspaces (Platform &amp; Partners)</option>
              <option value="direct">WhatsFlow Platform AI (Direct)</option>
              {workspaces
                .filter((w) => w.kind !== "platform")
                .map((w) => (
                  <option key={w.id} value={String(w.id)}>
                    {w.name}
                  </option>
                ))}
            </select>
          )}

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
          <div className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-amber-50/70 dark:bg-amber-950/20 border border-amber-200 dark:border-amber-900/50 px-3 py-2">
              <label className="inline-flex items-center gap-2 text-xs font-bold text-gray-800 dark:text-slate-100 cursor-pointer">
                <input
                  type="checkbox"
                  checked={allEscSelected}
                  onChange={toggleSelectAllEsc}
                  className="rounded"
                />
                <span>
                  {allEscSelected
                    ? `All Selected (${escalations.length})`
                    : `Select All (${escalations.length})`}
                </span>
              </label>

              <div className="flex flex-wrap items-center gap-2">
                {selectedEscIds.length > 0 && (
                  <>
                    <button
                      type="button"
                      disabled={escBusy}
                      onClick={() => void handleBulkEscalations("resolve", selectedEscIds, false)}
                      className="px-3 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-extrabold cursor-pointer disabled:opacity-60"
                    >
                      Mark Selected Resolved ({selectedEscIds.length})
                    </button>
                    <button
                      type="button"
                      disabled={escBusy}
                      onClick={() =>
                        setConfirmDialog({
                          variant: "danger",
                          title: `Delete ${selectedEscIds.length} Escalation(s)?`,
                          message: "Remove the selected escalation entries permanently?",
                          confirmLabel: `Delete ${selectedEscIds.length}`,
                          onConfirm: async () =>
                            handleBulkEscalations("delete", selectedEscIds, false),
                        })
                      }
                      className="px-3 py-1 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-[11px] font-extrabold cursor-pointer disabled:opacity-60"
                    >
                      Delete Selected ({selectedEscIds.length})
                    </button>
                  </>
                )}
                <button
                  type="button"
                  disabled={escBusy}
                  onClick={() =>
                    setConfirmDialog({
                      variant: "emerald",
                      title: "Mark All Escalations as Resolved?",
                      message: `Mark all ${escalations.length} unresolved escalation(s) as resolved?`,
                      confirmLabel: "Mark All Resolved",
                      onConfirm: async () => handleBulkEscalations("resolve", [], true),
                    })
                  }
                  className="px-3 py-1 rounded-lg bg-emerald-100 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-200 text-[11px] font-extrabold cursor-pointer disabled:opacity-60"
                >
                  Mark All Resolved
                </button>
                <button
                  type="button"
                  disabled={escBusy}
                  onClick={() =>
                    setConfirmDialog({
                      variant: "danger",
                      title: "Delete All Unresolved Escalations?",
                      message: `Permanently delete all ${escalations.length} unresolved escalation(s)?`,
                      confirmLabel: "Delete All",
                      onConfirm: async () => handleBulkEscalations("delete", [], true),
                    })
                  }
                  className="px-3 py-1 rounded-lg bg-rose-100 dark:bg-rose-950/40 text-rose-700 dark:text-rose-200 text-[11px] font-extrabold cursor-pointer disabled:opacity-60"
                >
                  Delete All
                </button>
              </div>
            </div>

            <div className="overflow-x-auto rounded-xl border border-gray-200 dark:border-slate-800">
              <table className="w-full text-left text-xs">
                <thead className="bg-gray-50 dark:bg-slate-800/80 text-[11px] font-bold uppercase text-gray-500 dark:text-slate-400">
                  <tr>
                    <th className="py-2.5 px-3 w-8">
                      <input
                        type="checkbox"
                        checked={allEscSelected}
                        onChange={toggleSelectAllEsc}
                        className="rounded"
                      />
                    </th>
                    <th className="py-2.5 px-3">Customer / Contact</th>
                    <th className="py-2.5 px-3">Stage</th>
                    <th className="py-2.5 px-3">Question &amp; Summary</th>
                    <th className="py-2.5 px-3 whitespace-nowrap">Time</th>
                    <th className="py-2.5 px-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                  {escalations.map((esc) => {
                    const escChecked = selectedEscIds.includes(esc.id);
                    return (
                      <tr
                        key={esc.id}
                        className={
                          escChecked
                            ? "bg-amber-50/50 dark:bg-amber-950/20"
                            : "hover:bg-gray-50/70 dark:hover:bg-slate-800/40"
                        }
                      >
                        <td className="py-2.5 px-3 align-top">
                          <input
                            type="checkbox"
                            checked={escChecked}
                            onChange={() => toggleOneEsc(esc.id)}
                            className="rounded mt-0.5"
                          />
                        </td>
                        <td className="py-2.5 px-3 align-top font-mono font-bold text-gray-900 dark:text-white">
                          <div>{esc.customer_phone}</div>
                          {showWorkspaceFilter && esc.workspace_name && (
                            <span className="mt-1 inline-block font-sans px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                              {esc.workspace_name}
                            </span>
                          )}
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
                            disabled={escBusy}
                            onClick={() => void handleResolveEscalation(esc.id)}
                            className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            Mark Resolved
                          </button>
                          <button
                            type="button"
                            disabled={escBusy}
                            onClick={() =>
                              setConfirmDialog({
                                variant: "danger",
                                title: "Delete Escalation?",
                                message: "Remove this escalation entry permanently?",
                                confirmLabel: "Delete",
                                onConfirm: async () => handleDeleteEscalation(esc.id),
                              })
                            }
                            className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/30 text-rose-600 dark:text-rose-300 text-[11px] font-bold cursor-pointer disabled:opacity-50"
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
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-bold text-gray-900 dark:text-white">
                                {item.sender_name}
                              </span>
                              {showWorkspaceFilter && item.workspace_name && (
                                <span className="px-1.5 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-[10px] font-bold text-slate-600 dark:text-slate-300">
                                  {item.workspace_name}
                                </span>
                              )}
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
                            <div className="flex flex-wrap items-center gap-1">
                              <span className="text-xs font-extrabold text-gray-900 dark:text-white truncate">
                                {item.sender_name}
                              </span>
                              {showWorkspaceFilter && item.workspace_name && (
                                <span className="px-1.5 py-0.5 rounded-full bg-slate-200/80 dark:bg-slate-700 text-[9px] font-bold text-slate-700 dark:text-slate-200">
                                  {item.workspace_name}
                                </span>
                              )}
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
        busy={deleting || escBusy}
        onClose={() => setConfirmDialog(null)}
        onConfirm={async () => {
          if (!confirmDialog) return;
          await confirmDialog.onConfirm();
          setConfirmDialog(null);
        }}
      />

      <ExportModal
        open={Boolean(exportDataset)}
        dataset={exportDataset}
        onClose={() => setExportDataset(null)}
        onExported={(format, count) => {
          emitToastAlert({
            variant: "success",
            title: "Export Downloaded",
            message: `Exported ${count} record(s) as ${format.toUpperCase()}.`,
          });
        }}
      />
    </div>
  );
}
