"use client";

import React, { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../lib/auth";
import { emitPopupAlert, emitToastAlert } from "./AlertSystem";
import { ButtonLoader } from "./Loaders";
import ExportModal from "./ExportModal";
import type { ExportDataset } from "../lib/exportUtils";

export interface MissedDemandItem {
  id: number;
  item_query: string;
  sample_message: string;
  channel: string;
  ask_count: number;
  last_asked_at: string | null;
}

interface AutomationControlsCardProps {
  settingsUrl: string;
  digestNowUrl: string;
  missedDemandsUrl?: string;
  resolveDemandUrlBase?: string;
  title?: string;
  subtitle?: string;
  enabledFeatures?: Record<string, boolean>;
}

const COLOR_SWATCHES = [
  { label: "Emerald", hex: "#059669" },
  { label: "Royal Blue", hex: "#2563eb" },
  { label: "Violet", hex: "#7c3aed" },
  { label: "Rose", hex: "#db2777" },
  { label: "Amber", hex: "#d97706" },
  { label: "Slate", hex: "#0f172a" },
];

export default function AutomationControlsCard({
  settingsUrl,
  digestNowUrl,
  missedDemandsUrl,
  resolveDemandUrlBase,
  title = "Smart Automations, Owner Digest & Chatbox Branding",
  subtitle = "Toggle automated WhatsApp owner digests, missed-demand tracking, unpaid order reminders, and your website chatbox accent color. Click Save to apply changes.",
  enabledFeatures,
}: AutomationControlsCardProps) {
  const featEnabled = useCallback(
    (key: string) => (!enabledFeatures ? true : enabledFeatures[key] !== false),
    [enabledFeatures]
  );
  const canDigest = featEnabled("feature_owner_digest");
  const canMissedDemand = featEnabled("feature_missed_demand");
  const canReminders = featEnabled("feature_unpaid_order_reminders");
  const canBranding = featEnabled("feature_chatbox_branding");
  const canExport = featEnabled("feature_data_exports");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [sendingDigest, setSendingDigest] = useState(false);

  const [digestEnabled, setDigestEnabled] = useState(false);
  const [digestFrequency, setDigestFrequency] = useState<"daily" | "weekly">("daily");
  const [demandTrackerEnabled, setDemandTrackerEnabled] = useState(true);
  const [autoRemindHours, setAutoRemindHours] = useState<number>(6);
  const [widgetBrandColor, setWidgetBrandColor] = useState<string>("#059669");

  const [demands, setDemands] = useState<MissedDemandItem[]>([]);
  const [loadingDemands, setLoadingDemands] = useState(false);
  const [resolvingId, setResolvingId] = useState<number | null>(null);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);

  const loadSettings = useCallback(async () => {
    if (!settingsUrl) return;
    setLoading(true);
    try {
      const res = await apiFetch(settingsUrl);
      if (res.ok) {
        const data = await res.json();
        setDigestEnabled(data.digest_enabled === true);
        setDigestFrequency(data.digest_frequency === "weekly" ? "weekly" : "daily");
        setDemandTrackerEnabled(data.demand_tracker_enabled !== false);
        setAutoRemindHours(Number(data.auto_remind_hours ?? 6));
        setWidgetBrandColor(
          typeof data.widget_brand_color === "string" && /^#[0-9a-fA-F]{6}$/.test(data.widget_brand_color.trim())
            ? data.widget_brand_color.trim()
            : "#059669"
        );
      }
    } catch {
      // Keep defaults on transient load error
    } finally {
      setLoading(false);
    }
  }, [settingsUrl]);

  const loadDemands = useCallback(async () => {
    if (!missedDemandsUrl) return;
    setLoadingDemands(true);
    try {
      const res = await apiFetch(missedDemandsUrl);
      if (res.ok) {
        const data = await res.json();
        setDemands(Array.isArray(data.items) ? data.items : []);
      }
    } catch {
      // Ignore
    } finally {
      setLoadingDemands(false);
    }
  }, [missedDemandsUrl]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  useEffect(() => {
    if (missedDemandsUrl && canMissedDemand) {
      void loadDemands();
    }
  }, [missedDemandsUrl, canMissedDemand, loadDemands]);

  async function handleSave() {
    setSaving(true);
    try {
      const cleanHex = /^#[0-9a-fA-F]{6}$/.test(widgetBrandColor.trim())
        ? widgetBrandColor.trim().toLowerCase()
        : "#059669";
      const bodyPayload: Record<string, unknown> = {
        digest_enabled: canDigest ? digestEnabled : false,
        digest_frequency: digestFrequency,
        demand_tracker_enabled: canMissedDemand ? demandTrackerEnabled : false,
        auto_remind_hours: canReminders ? autoRemindHours : 0,
      };
      if (canBranding) {
        bodyPayload.widget_brand_color = cleanHex;
      }
      const res = await apiFetch(settingsUrl, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(bodyPayload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      setWidgetBrandColor(cleanHex);
      emitToastAlert({
        variant: "success",
        title: "Automation & Branding Saved",
        message: "Your digest, demand tracker, order reminder, and chatbox color preferences were saved.",
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Could Not Save Settings",
        message: err instanceof Error ? err.message : "Failed to save automation settings.",
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleSendDigestNow() {
    setSendingDigest(true);
    try {
      const res = await apiFetch(digestNowUrl, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      emitPopupAlert({
        variant: data.sent ? "success" : "info",
        title: data.sent ? "Owner Digest Sent" : "Digest Preview Generated",
        message: data.sent
          ? `Sent WhatsApp summary to ${Array.isArray(data.targets) ? data.targets.join(", ") : "owner escalation phone"}.\n\n${data.preview || ""}`
          : `No escalation WhatsApp number was reached (sent=false). Preview:\n\n${data.preview || ""}`,
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Digest Failed",
        message: err instanceof Error ? err.message : "Could not send digest.",
      });
    } finally {
      setSendingDigest(false);
    }
  }

  async function handleResolveDemand(demandId: number) {
    if (!resolveDemandUrlBase) return;
    setResolvingId(demandId);
    try {
      const res = await apiFetch(`${resolveDemandUrlBase}/${demandId}/resolve`, {
        method: "POST",
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      setDemands((prev) => prev.filter((d) => d.id !== demandId));
      emitToastAlert({
        variant: "success",
        title: "Marked Resolved",
        message: "Removed from unresolved customer demand list.",
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Could Not Resolve",
        message: err instanceof Error ? err.message : "Failed to mark demand resolved.",
      });
    } finally {
      setResolvingId(null);
    }
  }

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">{title}</h3>
          <p className="text-xs text-gray-500 dark:text-slate-400">{subtitle}</p>
        </div>
        {loading && (
          <span className="text-[11px] font-semibold text-gray-400 dark:text-slate-500">Syncing...</span>
        )}
      </div>

      <div className="grid md:grid-cols-2 gap-3">
        {/* 1. Automated WhatsApp Owner Digest */}
        <div className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 space-y-2.5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                  Automated WhatsApp Owner Digest
                </span>
                {!canDigest && (
                  <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-black uppercase">
                    Upgrade Plan
                  </span>
                )}
              </div>
              <p className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5">
                Sends a concise summary of inquiries, voice notes, pending orders, and missed demand to your escalation WhatsApp number.
              </p>
            </div>
            <label className={`relative inline-flex items-center shrink-0 ${canDigest ? "cursor-pointer" : "opacity-45 cursor-not-allowed"}`}>
              <input
                type="checkbox"
                className="sr-only peer"
                disabled={!canDigest}
                checked={canDigest && digestEnabled}
                onChange={(e) => setDigestEnabled(e.target.checked)}
              />
              <div className="w-9 h-5 bg-gray-300 dark:bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:bg-emerald-600 after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-4" />
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <select
              value={digestFrequency}
              disabled={!canDigest || !digestEnabled}
              onChange={(e) => setDigestFrequency(e.target.value === "weekly" ? "weekly" : "daily")}
              className="px-2.5 py-1.5 rounded-lg border border-gray-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-semibold disabled:opacity-50"
            >
              <option value="daily">Daily Summary (every 24h)</option>
              <option value="weekly">Weekly Summary (every 7d)</option>
            </select>
            <button
              type="button"
              onClick={handleSendDigestNow}
              disabled={sendingDigest || !canDigest}
              className="px-3 py-1.5 rounded-lg border border-emerald-300 dark:border-emerald-700 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 text-xs font-bold hover:bg-emerald-100 dark:hover:bg-emerald-900/60 cursor-pointer disabled:opacity-50"
            >
              <ButtonLoader busy={sendingDigest} busyText="Sending..." idleText={canDigest ? "Send Digest Now" : "Locked on Current Plan"} />
            </button>
          </div>
        </div>

        {/* 2. Missed Demand Tracker */}
        <div className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 space-y-2.5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                  Missed Demand Tracker (&quot;What Customers Ask For&quot;)
                </span>
                {!canMissedDemand && (
                  <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-black uppercase">
                    Upgrade Plan
                  </span>
                )}
              </div>
              <p className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5">
                Records products or questions visitors asked about that were not found in your catalog so you can stock or teach them.
              </p>
            </div>
            <label className={`relative inline-flex items-center shrink-0 ${canMissedDemand ? "cursor-pointer" : "opacity-45 cursor-not-allowed"}`}>
              <input
                type="checkbox"
                className="sr-only peer"
                disabled={!canMissedDemand}
                checked={canMissedDemand && demandTrackerEnabled}
                onChange={(e) => setDemandTrackerEnabled(e.target.checked)}
              />
              <div className="w-9 h-5 bg-gray-300 dark:bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:bg-emerald-600 after:content-[''] after:top-[2px] after:left-[2px] after:absolute after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-4" />
            </label>
          </div>
          <div className="text-[11px] font-semibold text-gray-600 dark:text-slate-300">
            Status: {!canMissedDemand ? "Upgrade your WhatsFlow plan to unlock Missed Demand tracking" : demandTrackerEnabled ? "Active — logging unmatched customer searches" : "Paused — unmatched searches will not be recorded"}
          </div>
        </div>

        {/* 3. Smart Unpaid Order Reminder */}
        <div className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 space-y-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs font-extrabold text-gray-900 dark:text-white">
              Smart Unpaid Order Follow-Up Reminder
            </span>
            {!canReminders && (
              <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-black uppercase">
                Upgrade Plan
              </span>
            )}
          </div>
          <p className="text-[11px] text-gray-500 dark:text-slate-400">
            Automatically sends a gentle WhatsApp reminder inside the 24-hour customer care window for pending orders awaiting payment.
          </p>
          <select
            value={canReminders ? autoRemindHours : 0}
            disabled={!canReminders}
            onChange={(e) => setAutoRemindHours(Number(e.target.value))}
            className="w-full sm:w-auto px-3 py-1.5 rounded-lg border border-gray-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-semibold disabled:opacity-50"
          >
            <option value={0}>{canReminders ? "Off (Manual follow-up only)" : "Locked on Current Plan"}</option>
            <option value={2}>Remind after 2 hours</option>
            <option value={6}>Remind after 6 hours (Recommended)</option>
            <option value={12}>Remind after 12 hours</option>
            <option value={18}>Remind after 18 hours</option>
          </select>
        </div>

        {/* 4. Chatbox Brand Color Customizer */}
        <div className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40 p-3.5 space-y-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs font-extrabold text-gray-900 dark:text-white">
              Website Chatbox Accent Color
            </span>
            {!canBranding && (
              <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-black uppercase">
                Upgrade Plan
              </span>
            )}
          </div>
          <p className="text-[11px] text-gray-500 dark:text-slate-400">
            Styles your embedded chat launcher button, header, and send icon to match your brand.
          </p>
          <div className={`flex flex-wrap items-center gap-2 ${!canBranding ? "opacity-50 pointer-events-none" : ""}`}>
            <input
              type="color"
              value={/^#[0-9a-fA-F]{6}$/.test(widgetBrandColor) ? widgetBrandColor : "#059669"}
              onChange={(e) => setWidgetBrandColor(e.target.value)}
              className="w-9 h-8 rounded-lg border border-gray-300 dark:border-slate-700 cursor-pointer bg-transparent p-0.5"
            />
            <input
              type="text"
              value={widgetBrandColor}
              onChange={(e) => setWidgetBrandColor(e.target.value)}
              placeholder="#059669"
              maxLength={7}
              className="w-24 px-2.5 py-1.5 rounded-lg border border-gray-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
            />
            <div className="flex items-center gap-1.5">
              {COLOR_SWATCHES.map((s) => (
                <button
                  key={s.hex}
                  type="button"
                  title={s.label}
                  onClick={() => setWidgetBrandColor(s.hex)}
                  style={{ backgroundColor: s.hex }}
                  className={`w-5 h-5 rounded-full border-2 cursor-pointer transition-transform hover:scale-110 ${
                    widgetBrandColor.toLowerCase() === s.hex.toLowerCase()
                      ? "border-gray-900 dark:border-white scale-110"
                      : "border-white dark:border-slate-800"
                  }`}
                />
              ))}
            </div>
          </div>
        </div>
      </div>

      <div className="flex items-center justify-end pt-1">
        <button
          type="button"
          onClick={handleSave}
          disabled={saving}
          className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
        >
          <ButtonLoader busy={saving} busyText="Saving..." idleText="Save Automation & Branding" />
        </button>
      </div>

      {/* Missed Demands List (shown when missedDemandsUrl is supplied) */}
      {missedDemandsUrl && (
        <div className="pt-3 border-t border-gray-200 dark:border-slate-800 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h4 className="text-xs font-extrabold text-gray-900 dark:text-white">
                What Customers Are Asking For ({demands.length})
              </h4>
              <p className="text-[11px] text-gray-500 dark:text-slate-400">
                Unmatched product or service queries captured from WhatsApp &amp; Website Chatbox.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!canExport || demands.length === 0}
                onClick={() =>
                  setExportDataset({
                    title: "Customer Missed Demands",
                    subtitle: "Unmatched product & service requests captured by AI",
                    filenameBase: "whatsflow_missed_demands",
                    sheetName: "Missed Demands",
                    rows: demands,
                    columns: [
                      { header: "Requested Item / Query", accessor: (d: MissedDemandItem) => d.item_query, width: 24 },
                      { header: "Times Asked", accessor: (d: MissedDemandItem) => d.ask_count, width: 10 },
                      { header: "Channel", accessor: (d: MissedDemandItem) => d.channel, width: 12 },
                      { header: "Sample Message", accessor: (d: MissedDemandItem) => d.sample_message || "", width: 32 },
                      { header: "Last Asked", accessor: (d: MissedDemandItem) => d.last_asked_at ? new Date(d.last_asked_at).toLocaleString() : "", width: 18 },
                    ],
                  })
                }
                className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold cursor-pointer disabled:opacity-40"
              >
                {canExport ? "Export" : "Export (Locked)"}
              </button>
              <button
                type="button"
                onClick={() => void loadDemands()}
                disabled={loadingDemands || !canMissedDemand}
                className="px-2.5 py-1 rounded-lg border border-gray-300 dark:border-slate-700 text-[11px] font-bold hover:bg-gray-50 dark:hover:bg-slate-800 cursor-pointer disabled:opacity-50"
              >
                {loadingDemands ? "Refreshing..." : "Refresh"}
              </button>
            </div>
          </div>

          {!canMissedDemand ? (
            <div className="rounded-xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/60 dark:bg-amber-950/20 p-4 text-center text-xs font-semibold text-amber-900 dark:text-amber-200">
              Missed Demand tracking &amp; insights require upgrading your WhatsFlow Business plan.
            </div>
          ) : demands.length === 0 ? (
            <div className="rounded-xl border border-dashed border-gray-200 dark:border-slate-800 p-4 text-center text-xs text-gray-500 dark:text-slate-400">
              No unresolved missed demands right now.
            </div>
          ) : (
            <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
              {demands.map((d) => (
                <div
                  key={d.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50 dark:bg-slate-800/50 px-3 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="font-extrabold text-gray-900 dark:text-white truncate">
                        {d.item_query}
                      </span>
                      <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
                        {d.ask_count}x asked
                      </span>
                      <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold uppercase bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-200">
                        {d.channel}
                      </span>
                    </div>
                    {d.sample_message && (
                      <p className="text-[11px] text-gray-500 dark:text-slate-400 truncate mt-0.5">
                        &ldquo;{d.sample_message}&rdquo;
                      </p>
                    )}
                  </div>
                  {resolveDemandUrlBase && (
                    <button
                      type="button"
                      onClick={() => void handleResolveDemand(d.id)}
                      disabled={resolvingId === d.id}
                      className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold cursor-pointer disabled:opacity-60 shrink-0"
                    >
                      {resolvingId === d.id ? "Resolving..." : "Mark Resolved"}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <ExportModal
        open={Boolean(exportDataset)}
        dataset={exportDataset}
        onClose={() => setExportDataset(null)}
        onExported={(format, count) => {
          emitToastAlert({
            variant: "success",
            title: "Export Downloaded",
            message: `Exported ${count} missed demand item(s) as ${format.toUpperCase()}.`,
          });
        }}
      />
    </div>
  );
}
