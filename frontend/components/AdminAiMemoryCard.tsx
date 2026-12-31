"use client";

import React, { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../lib/auth";
import {
  ConfirmAlertModal,
  ConfirmDialogOptions,
  emitPopupAlert,
  emitToastAlert,
} from "./AlertSystem";
import ExportModal from "./ExportModal";
import { ButtonLoader } from "./Loaders";
import type { ExportDataset } from "../lib/exportUtils";

interface AiMemoryRuleItem {
  id: number;
  business_id: number;
  workspace_name: string;
  is_platform_bot: boolean;
  partner_slug: string;
  topic_key: string;
  title: string;
  instruction_text: string;
  is_active: boolean;
  source_channel: string;
  updated_by_name: string;
  updated_by_phone: string;
  updated_at: string | null;
}

interface AiMemoryRevisionItem {
  id: number;
  rule_id: number | null;
  business_id: number;
  workspace_name: string;
  topic_key: string;
  title: string;
  previous_memory: string;
  new_memory: string;
  action: string;
  source_channel: string;
  changed_by_name: string;
  changed_by_phone: string;
  created_at: string | null;
}

interface WorkspaceOption {
  id: number;
  name: string;
  is_platform_bot: boolean;
  partner_slug: string;
}

interface AdminAiMemoryCardProps {
  initialTeachEnabled?: boolean;
  defaultWorkspaceId?: number | null;
}

function formatMemoryDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function channelBadgeCls(chan: string): string {
  const c = (chan || "").toLowerCase();
  if (c === "whatsapp") return "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200";
  if (c === "message_log") return "bg-sky-100 text-sky-800 dark:bg-sky-950/50 dark:text-sky-200";
  return "bg-indigo-100 text-indigo-800 dark:bg-indigo-950/50 dark:text-indigo-200";
}

function actionBadgeCls(act: string): string {
  const a = (act || "").toLowerCase();
  if (a === "revert") return "bg-amber-100 text-amber-900 dark:bg-amber-950/50 dark:text-amber-200";
  if (a === "create") return "bg-teal-100 text-teal-800 dark:bg-teal-950/50 dark:text-teal-200";
  return "bg-purple-100 text-purple-800 dark:bg-purple-950/50 dark:text-purple-200";
}

export default function AdminAiMemoryCard({
  initialTeachEnabled = true,
  defaultWorkspaceId = null,
}: AdminAiMemoryCardProps) {
  const [teachEnabled, setTeachEnabled] = useState<boolean>(initialTeachEnabled);
  const [togglingTeach, setTogglingTeach] = useState<boolean>(false);

  const [viewMode, setViewMode] = useState<"history" | "rules">("history");
  const [filterWorkspaceId, setFilterWorkspaceId] = useState<string>("all");
  const [search, setSearch] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");

  const [rules, setRules] = useState<AiMemoryRuleItem[]>([]);
  const [revisions, setRevisions] = useState<AiMemoryRevisionItem[]>([]);
  const [workspaces, setWorkspaces] = useState<WorkspaceOption[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const [showAddForm, setShowAddForm] = useState<boolean>(false);
  const [formBizId, setFormBizId] = useState<string>(defaultWorkspaceId ? String(defaultWorkspaceId) : "");
  const [formTopicKey, setFormTopicKey] = useState<string>("");
  const [formTitle, setFormTitle] = useState<string>("");
  const [formInstruction, setFormInstruction] = useState<string>("");
  const [savingRule, setSavingRule] = useState<boolean>(false);

  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogOptions | null>(null);
  const [confirmBusy, setConfirmBusy] = useState<boolean>(false);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 260);
    return () => clearTimeout(t);
  }, [search]);

  const fetchMemoryData = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (filterWorkspaceId !== "all") qs.set("business_id", filterWorkspaceId);
      if (debouncedSearch) qs.set("search", debouncedSearch);
      const qStr = qs.toString();
      const res = await apiFetch(`/api/v1/admin/ai-memory${qStr ? `?${qStr}` : ""}`);
      if (!res.ok) return;
      const data = await res.json();
      setTeachEnabled(data.whatsapp_ai_teach_enabled !== false);
      setRules(Array.isArray(data.rules) ? data.rules : []);
      setRevisions(Array.isArray(data.revisions) ? data.revisions : []);
      setWorkspaces(Array.isArray(data.workspaces) ? data.workspaces : []);
    } catch {
      // Transient fetch failure handled quietly; manual Refresh stays available
    } finally {
      setLoading(false);
    }
  }, [filterWorkspaceId, debouncedSearch]);

  useEffect(() => {
    let active = true;
    const qs = new URLSearchParams();
    if (filterWorkspaceId !== "all") qs.set("business_id", filterWorkspaceId);
    if (debouncedSearch) qs.set("search", debouncedSearch);
    const qStr = qs.toString();
    void apiFetch(`/api/v1/admin/ai-memory${qStr ? `?${qStr}` : ""}`)
      .then(async (res) => {
        if (!active || !res.ok) return;
        const data = await res.json();
        if (!active) return;
        setTeachEnabled(data.whatsapp_ai_teach_enabled !== false);
        setRules(Array.isArray(data.rules) ? data.rules : []);
        setRevisions(Array.isArray(data.revisions) ? data.revisions : []);
        setWorkspaces(Array.isArray(data.workspaces) ? data.workspaces : []);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [filterWorkspaceId, debouncedSearch]);

  async function handleToggleWhatsappTeach(nextEnabled: boolean) {
    setTogglingTeach(true);
    try {
      const res = await apiFetch("/api/v1/admin/settings/whatsapp-ai-teach", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not update WhatsApp AI teaching toggle.");
      setTeachEnabled(Boolean(data.enabled));
      emitToastAlert({
        variant: "success",
        title: Boolean(data.enabled) ? "WhatsApp AI Teaching Enabled" : "WhatsApp AI Teaching Paused",
        message: Boolean(data.enabled)
          ? "Verified Super Admin / Developer phones can now teach and update AI memory directly on WhatsApp."
          : "WhatsApp memory updates are paused; AI still follows saved rules.",
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Update Failed",
        message: err instanceof Error ? err.message : "Could not save toggle setting.",
      });
    } finally {
      setTogglingTeach(false);
    }
  }

  async function handleSaveRule(e: React.FormEvent) {
    e.preventDefault();
    if (!formTitle.trim() || !formInstruction.trim()) return;
    setSavingRule(true);
    try {
      const res = await apiFetch("/api/v1/admin/ai-memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          business_id: formBizId ? Number(formBizId) : undefined,
          topic_title: formTitle.trim(),
          topic_key: formTopicKey.trim() || undefined,
          instruction: formInstruction.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed saving AI memory rule.");
      setShowAddForm(false);
      setFormTopicKey("");
      setFormTitle("");
      setFormInstruction("");
      emitToastAlert({
        variant: "success",
        title: data.action === "create" ? "AI Memory Saved" : "AI Memory Updated",
        message: `"${data.title}" is live across WhatsApp and Chatbox, with full rollback history recorded.`,
      });
      await fetchMemoryData();
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Could Not Save Rule",
        message: err instanceof Error ? err.message : "Failed saving rule.",
      });
    } finally {
      setSavingRule(false);
    }
  }

  async function handleApplyRevision(revId: number, mode: "previous" | "new") {
    setBusyId(revId);
    setConfirmBusy(true);
    try {
      const res = await apiFetch(`/api/v1/admin/ai-memory/revisions/${revId}/apply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not apply memory version.");
      emitToastAlert({
        variant: "success",
        title: mode === "previous" ? "Reverted to Previous Memory" : "Applied Selected Memory",
        message: data.is_active
          ? `"${data.title}" updated immediately.`
          : `"${data.title}" was deactivated cleanly.`,
      });
      await fetchMemoryData();
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Rollback Failed",
        message: err instanceof Error ? err.message : "Could not change memory version.",
      });
    } finally {
      setBusyId(null);
      setConfirmBusy(false);
    }
  }

  async function handleDeleteRevision(revId: number) {
    setBusyId(revId);
    setConfirmBusy(true);
    try {
      const res = await apiFetch(`/api/v1/admin/ai-memory/revisions/${revId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed deleting revision log.");
      setRevisions((prev) => prev.filter((r) => r.id !== revId));
      emitToastAlert({ variant: "success", title: "Revision Removed", message: "Deleted history record." });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Delete Failed",
        message: err instanceof Error ? err.message : "Could not delete revision entry.",
      });
    } finally {
      setBusyId(null);
      setConfirmBusy(false);
    }
  }

  async function handleRevertRule(ruleId: number) {
    setBusyId(ruleId);
    setConfirmBusy(true);
    try {
      const res = await apiFetch(`/api/v1/admin/ai-memory/${ruleId}/revert`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not revert rule.");
      emitToastAlert({
        variant: "success",
        title: "Rule Reverted",
        message: data.is_active
          ? `Restored "${data.title}" to previous wording.`
          : `Deactivated "${data.title}".`,
      });
      await fetchMemoryData();
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Revert Failed",
        message: err instanceof Error ? err.message : "Could not revert rule.",
      });
    } finally {
      setBusyId(null);
      setConfirmBusy(false);
    }
  }

  async function handleDeleteRule(ruleId: number) {
    setBusyId(ruleId);
    setConfirmBusy(true);
    try {
      const res = await apiFetch(`/api/v1/admin/ai-memory/${ruleId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed deleting AI memory rule.");
      emitToastAlert({ variant: "success", title: "Rule Deleted", message: "Removed AI memory rule and its revisions." });
      await fetchMemoryData();
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Delete Failed",
        message: err instanceof Error ? err.message : "Could not delete rule.",
      });
    } finally {
      setBusyId(null);
      setConfirmBusy(false);
    }
  }

  const activeRules = rules.filter((r) => r.is_active);

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
      {/* Header + Developer-Only WhatsApp Teach Toggle */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 pb-3 border-b border-gray-200 dark:border-slate-800">
        <div>
          <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
            AI Brain Memory, WhatsApp Teaching &amp; Rollback History
          </h3>
          <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">
            Track every correction saved from WhatsApp, Message Log, or Super Admin. Compare{" "}
            <strong>Previous</strong> vs <strong>Latest</strong> memory and revert anytime in one click.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-indigo-200 dark:border-indigo-800/60 bg-indigo-50/70 dark:bg-indigo-950/30 px-3.5 py-2.5 shrink-0">
          <div className="min-w-0">
            <div className="text-xs font-extrabold text-indigo-950 dark:text-indigo-100">
              Allow WhatsApp AI Teaching
            </div>
            <div className="text-[11px] text-indigo-800/80 dark:text-indigo-200/80">
              Developer &amp; Super Admin numbers only
            </div>
          </div>
          <label className="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              type="checkbox"
              className="sr-only peer"
              checked={teachEnabled}
              disabled={togglingTeach}
              onChange={(e) => {
                const nextEnabled = e.target.checked;
                setConfirmDialog({
                  variant: nextEnabled ? "emerald" : "warning",
                  title: nextEnabled ? "Enable WhatsApp AI Teaching?" : "Pause WhatsApp AI Teaching?",
                  message: nextEnabled
                    ? "Verified Super Admin & Developer numbers will be allowed to save/update AI memory rules via WhatsApp confirmation."
                    : "Admins will not be able to update AI memory rules from WhatsApp until re-enabled (existing saved rules remain active).",
                  confirmLabel: nextEnabled ? "Yes, Enable Teaching" : "Yes, Pause Teaching",
                  onConfirm: async () => handleToggleWhatsappTeach(nextEnabled),
                });
              }}
            />
            <div className="w-10 h-5 bg-gray-300 dark:bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:bg-emerald-600 after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-5" />
          </label>
        </div>
      </div>

      {/* Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setViewMode("history")}
            className={`px-3 py-1.5 rounded-xl text-xs font-extrabold cursor-pointer transition ${
              viewMode === "history"
                ? "bg-indigo-600 text-white"
                : "bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200"
            }`}
          >
            Change History ({revisions.length})
          </button>
          <button
            type="button"
            onClick={() => setViewMode("rules")}
            className={`px-3 py-1.5 rounded-xl text-xs font-extrabold cursor-pointer transition ${
              viewMode === "rules"
                ? "bg-emerald-600 text-white"
                : "bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200"
            }`}
          >
            Active Memory ({activeRules.length})
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 flex-1 justify-end min-w-[240px]">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search topic, previous, or new memory..."
            className="flex-1 min-w-[170px] max-w-xs bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
          />
          <select
            value={filterWorkspaceId}
            onChange={(e) => setFilterWorkspaceId(e.target.value)}
            aria-label="Filter AI memory by workspace"
            className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs font-semibold"
          >
            <option value="all">All Workspaces</option>
            {workspaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => {
              setFormTopicKey("");
              setFormTitle("");
              setFormInstruction("");
              setFormBizId(defaultWorkspaceId ? String(defaultWorkspaceId) : "");
              setShowAddForm((v) => !v);
            }}
            className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold cursor-pointer"
          >
            {showAddForm ? "Close Form" : "+ Add Memory Rule"}
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => void fetchMemoryData()}
            className="px-3 py-1.5 rounded-xl border border-gray-300 dark:border-slate-700 text-xs font-bold hover:bg-gray-50 dark:hover:bg-slate-800 cursor-pointer disabled:opacity-60"
          >
            <ButtonLoader busy={loading} busyText="Refreshing..." idleText="Refresh" />
          </button>
          <button
            type="button"
            disabled={viewMode === "history" ? revisions.length === 0 : activeRules.length === 0}
            onClick={() => {
              if (viewMode === "history") {
                setExportDataset({
                  title: "AI Memory Change History",
                  filenameBase: "whatsflow_ai_memory_revisions",
                  sheetName: "AI Revisions",
                  rows: revisions,
                  columns: [
                    { header: "Rev ID", accessor: (r: AiMemoryRevisionItem) => `#${r.id}`, width: 8 },
                    { header: "Workspace", accessor: (r: AiMemoryRevisionItem) => r.workspace_name, width: 18 },
                    { header: "Topic", accessor: (r: AiMemoryRevisionItem) => r.title, width: 20 },
                    { header: "Action", accessor: (r: AiMemoryRevisionItem) => r.action, width: 10 },
                    { header: "Channel", accessor: (r: AiMemoryRevisionItem) => r.source_channel, width: 12 },
                    { header: "Previous Memory", accessor: (r: AiMemoryRevisionItem) => r.previous_memory || "(New)", width: 28 },
                    { header: "New Memory", accessor: (r: AiMemoryRevisionItem) => r.new_memory || "(Deactivated)", width: 28 },
                    { header: "Changed By", accessor: (r: AiMemoryRevisionItem) => r.changed_by_name || r.changed_by_phone || "", width: 16 },
                    { header: "Date", accessor: (r: AiMemoryRevisionItem) => formatMemoryDate(r.created_at), width: 16 },
                  ],
                });
              } else {
                setExportDataset({
                  title: "Active AI Memory Rules",
                  filenameBase: "whatsflow_active_ai_memory",
                  sheetName: "Active Rules",
                  rows: activeRules,
                  columns: [
                    { header: "ID", accessor: (r: AiMemoryRuleItem) => `#${r.id}`, width: 8 },
                    { header: "Workspace", accessor: (r: AiMemoryRuleItem) => r.workspace_name, width: 18 },
                    { header: "Topic", accessor: (r: AiMemoryRuleItem) => r.title, width: 22 },
                    { header: "Active Instruction", accessor: (r: AiMemoryRuleItem) => r.instruction_text, width: 38 },
                    { header: "Source", accessor: (r: AiMemoryRuleItem) => r.source_channel, width: 12 },
                    { header: "Updated By", accessor: (r: AiMemoryRuleItem) => r.updated_by_name || "", width: 16 },
                    { header: "Updated At", accessor: (r: AiMemoryRuleItem) => formatMemoryDate(r.updated_at), width: 16 },
                  ],
                });
              }
            }}
            className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer disabled:opacity-40"
          >
            Export
          </button>
        </div>
      </div>

      {/* Add / Edit Rule Form */}
      {showAddForm && (
        <form
          onSubmit={handleSaveRule}
          className="rounded-xl border border-indigo-200 dark:border-indigo-800/60 bg-indigo-50/40 dark:bg-indigo-950/20 p-3.5 space-y-2.5"
        >
          <div className="grid sm:grid-cols-2 gap-2.5">
            <div>
              <label className="block text-[11px] font-bold mb-1">Target Workspace</label>
              <select
                value={formBizId}
                onChange={(e) => setFormBizId(e.target.value)}
                className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-semibold"
              >
                <option value="">WhatsFlow Platform AI (Global)</option>
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Topic / Rule Title *</label>
              <input
                required
                value={formTitle}
                onChange={(e) => setFormTitle(e.target.value)}
                placeholder="e.g. Business Onboarding & Live Sync Flow"
                className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
          </div>
          <div>
            <label className="block text-[11px] font-bold mb-1">Instruction / Official Answer *</label>
            <textarea
              required
              rows={3}
              value={formInstruction}
              onChange={(e) => setFormInstruction(e.target.value)}
              placeholder="Explain exactly what the AI should remember or answer..."
              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowAddForm(false)}
              className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={savingRule}
              className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
            >
              <ButtonLoader busy={savingRule} busyText="Saving..." idleText="Save to AI Brain" />
            </button>
          </div>
        </form>
      )}

      {/* VIEW 1: CHANGE HISTORY (Previous vs Latest Memory + One-Click Revert) */}
      {viewMode === "history" && (
        <div className="space-y-3">
          {revisions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500 dark:text-slate-400">
              No AI memory changes recorded yet. Tell your AI on WhatsApp what to remember or correct, and every{" "}
              <strong>Previous vs Latest</strong> memory version will appear here automatically.
            </div>
          ) : (
            revisions.map((rev) => (
              <div
                key={rev.id}
                className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 space-y-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                      {rev.title}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-200/80 dark:bg-slate-700 text-slate-800 dark:text-slate-200">
                      {rev.workspace_name}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${actionBadgeCls(rev.action)}`}>
                      {rev.action}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${channelBadgeCls(rev.source_channel)}`}>
                      {rev.source_channel.replace("_", " ")}
                    </span>
                  </div>
                  <div className="text-[11px] text-gray-500 dark:text-slate-400">
                    {rev.changed_by_name || rev.changed_by_phone || "Admin"} &middot; {formatMemoryDate(rev.created_at)}
                  </div>
                </div>

                <div className="grid md:grid-cols-2 gap-2.5 text-xs">
                  <div className="rounded-xl border border-rose-200/80 dark:border-rose-900/50 bg-rose-50/50 dark:bg-rose-950/20 p-2.5">
                    <div className="text-[10px] font-black uppercase tracking-wide text-rose-700 dark:text-rose-300 mb-1">
                      Previous Memory
                    </div>
                    <p className="text-gray-700 dark:text-slate-200 whitespace-pre-wrap leading-relaxed">
                      {rev.previous_memory || "(Brand new memory — nothing saved before this)"}
                    </p>
                  </div>
                  <div className="rounded-xl border border-emerald-200/80 dark:border-emerald-900/50 bg-emerald-50/50 dark:bg-emerald-950/20 p-2.5">
                    <div className="text-[10px] font-black uppercase tracking-wide text-emerald-700 dark:text-emerald-300 mb-1">
                      Latest / Saved Memory
                    </div>
                    <p className="text-gray-800 dark:text-slate-100 whitespace-pre-wrap leading-relaxed">
                      {rev.new_memory || "(Deactivated / cleared from AI brain)"}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    disabled={busyId === rev.id}
                    onClick={() =>
                      setConfirmDialog({
                        variant: "warning",
                        title: rev.previous_memory
                          ? `Revert "${rev.title}" to Previous Memory?`
                          : `Undo & Deactivate "${rev.title}"?`,
                        message: rev.previous_memory
                          ? "Restore the previous memory text into the live AI brain right now? This change is also recorded in history."
                          : "Deactivate this newly added rule so the AI stops using it? You can re-apply it anytime.",
                        confirmLabel: rev.previous_memory ? "Revert to Previous" : "Undo / Deactivate",
                        onConfirm: async () => handleApplyRevision(rev.id, "previous"),
                      })
                    }
                    className="px-3 py-1.5 rounded-lg bg-amber-100 dark:bg-amber-950/50 text-amber-900 dark:text-amber-200 text-[11px] font-extrabold cursor-pointer disabled:opacity-50"
                  >
                    {rev.previous_memory ? "Revert to Previous" : "Undo / Deactivate"}
                  </button>
                  {rev.new_memory && (
                    <button
                      type="button"
                      disabled={busyId === rev.id}
                      onClick={() =>
                        setConfirmDialog({
                          variant: "emerald",
                          title: `Apply Saved Version for "${rev.title}"?`,
                          message: "Make the Saved Memory text from this revision the active AI rule right now?",
                          confirmLabel: "Apply This Version",
                          onConfirm: async () => handleApplyRevision(rev.id, "new"),
                        })
                      }
                      className="px-3 py-1.5 rounded-lg bg-emerald-100 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-200 text-[11px] font-extrabold cursor-pointer disabled:opacity-50"
                    >
                      Apply This Version
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busyId === rev.id}
                    onClick={() =>
                      setConfirmDialog({
                        variant: "danger",
                        title: "Delete Revision Log Entry?",
                        message: "Remove this history record entry? Active rules remain unchanged.",
                        confirmLabel: "Delete Entry",
                        onConfirm: async () => handleDeleteRevision(rev.id),
                      })
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                  >
                    Delete Log
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* VIEW 2: ACTIVE MEMORY RULES */}
      {viewMode === "rules" && (
        <div className="space-y-2.5">
          {activeRules.length === 0 ? (
            <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500 dark:text-slate-400">
              No active AI memory rules right now. Add a rule above or teach the AI directly from WhatsApp.
            </div>
          ) : (
            activeRules.map((rule) => (
              <div
                key={rule.id}
                className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 flex flex-col sm:flex-row sm:items-start justify-between gap-3 text-xs"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-extrabold text-gray-900 dark:text-white">{rule.title}</span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800 dark:bg-indigo-950/50 dark:text-indigo-200">
                      {rule.workspace_name}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${channelBadgeCls(rule.source_channel)}`}>
                      {rule.source_channel.replace("_", " ")}
                    </span>
                  </div>
                  <p className="text-gray-700 dark:text-slate-200 whitespace-pre-wrap leading-relaxed">
                    {rule.instruction_text}
                  </p>
                  <div className="text-[11px] text-gray-500 dark:text-slate-400">
                    Updated by {rule.updated_by_name || rule.updated_by_phone || "Admin"} &middot;{" "}
                    {formatMemoryDate(rule.updated_at)}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      setFormBizId(String(rule.business_id));
                      setFormTopicKey(rule.topic_key);
                      setFormTitle(rule.title);
                      setFormInstruction(rule.instruction_text);
                      setShowAddForm(true);
                    }}
                    className="px-2.5 py-1.5 rounded-lg bg-indigo-100 dark:bg-indigo-950/50 text-indigo-800 dark:text-indigo-200 text-[11px] font-bold cursor-pointer"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    disabled={busyId === rule.id}
                    onClick={() =>
                      setConfirmDialog({
                        variant: "warning",
                        title: `Revert "${rule.title}"?`,
                        message: "Roll this active rule back to its previous memory version (or deactivate if newly created)?",
                        confirmLabel: "Revert Rule",
                        onConfirm: async () => handleRevertRule(rule.id),
                      })
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-amber-100 dark:bg-amber-950/50 text-amber-900 dark:text-amber-200 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                  >
                    Revert Last Change
                  </button>
                  <button
                    type="button"
                    disabled={busyId === rule.id}
                    onClick={() =>
                      setConfirmDialog({
                        variant: "danger",
                        title: `Delete "${rule.title}"?`,
                        message: "Permanently remove this active rule and its revision history?",
                        confirmLabel: "Delete Rule",
                        onConfirm: async () => handleDeleteRule(rule.id),
                      })
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      <ConfirmAlertModal
        dialog={confirmDialog}
        busy={confirmBusy}
        onClose={() => {
          if (!confirmBusy) setConfirmDialog(null);
        }}
        onConfirm={async () => {
          if (!confirmDialog || confirmBusy) return;
          setConfirmBusy(true);
          try {
            await confirmDialog.onConfirm();
          } finally {
            setConfirmBusy(false);
            setConfirmDialog(null);
          }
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
            message: `Exported ${count} AI memory record(s) as ${format.toUpperCase()}.`,
          });
        }}
      />
    </div>
  );
}
