"use client";

import React, { useEffect, useState } from "react";
import { apiFetch } from "@/lib/auth";
import {
  ConfirmAlertModal,
  ConfirmDialogOptions,
  emitPopupAlert,
  emitToastAlert,
} from "@/components/AlertSystem";
import { ButtonLoader } from "@/components/Loaders";
import PasswordInput from "./PasswordInput";

interface StorePasskeyModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  storeId?: number | null;
  sourceStoreId?: number | null;
  storeLabel?: string;
  mode?: "claim" | "verify_open" | "unlink";
  confirmLabel?: string;
  onClose: () => void;
  onSuccess: (result: { store?: { id: number; name: string; store_code: string } }) => void;
}

export function StorePasskeyModal({
  open,
  title,
  subtitle,
  storeId,
  sourceStoreId,
  storeLabel,
  mode = "claim",
  confirmLabel,
  onClose,
  onSuccess,
}: StorePasskeyModalProps) {
  const [storeIdentifier, setStoreIdentifier] = useState("");
  const [passkey, setPasskey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [sendingEmail, setSendingEmail] = useState(false);
  const [emailInfo, setEmailInfo] = useState("");
  const [otpExpiresAt, setOtpExpiresAt] = useState<string | null>(null);
  const [remainingSec, setRemainingSec] = useState<number>(0);
  const [confirmUnlink, setConfirmUnlink] = useState<ConfirmDialogOptions | null>(null);

  useEffect(() => {
    if (!open) {
      setStoreIdentifier("");
      setPasskey("");
      setEmailInfo("");
      setOtpExpiresAt(null);
      setRemainingSec(0);
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open || !otpExpiresAt) {
      setRemainingSec(0);
      return;
    }
    const targetMs = new Date(otpExpiresAt).getTime();
    if (!Number.isFinite(targetMs)) return;
    const tick = () => {
      const diff = Math.max(0, Math.floor((targetMs - Date.now()) / 1000));
      setRemainingSec(diff);
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [open, otpExpiresAt]);

  function formatCountdown(secs: number): string {
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    const mm = String(m).padStart(2, "0");
    const ss = String(s).padStart(2, "0");
    return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  if (!open) return null;

  async function handleSendEmail() {
    if (!storeId && !storeIdentifier.trim()) {
      emitPopupAlert({
        variant: "warning",
        title: "Store Required",
        message: "Enter the Store #Code or Store Name first so we know which owner to email.",
      });
      return;
    }
    setSendingEmail(true);
    setEmailInfo("");
    try {
      const res = await apiFetch("/api/v1/stores/passkey/email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          storeId
            ? {
                store_id: storeId,
                ...(sourceStoreId ? { source_store_id: sourceStoreId } : {}),
              }
            : {
                store_identifier: storeIdentifier.trim(),
                ...(sourceStoreId ? { source_store_id: sourceStoreId } : {}),
              }
        ),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const msg = data.message || "6-digit Store OTP sent to the rightful owner's email.";
      setEmailInfo(msg);
      if (data.expires_at) setOtpExpiresAt(String(data.expires_at));
      emitToastAlert({ variant: "success", title: "OTP Sent", message: msg });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Could Not Send OTP",
        message: err instanceof Error ? err.message : "Failed to email Store OTP.",
      });
    } finally {
      setSendingEmail(false);
    }
  }

  async function executeSubmit() {
    setSubmitting(true);
    try {
      const endpoint =
        mode === "unlink"
          ? "/api/v1/stores/unlink"
          : mode === "verify_open" && storeId
          ? `/api/v1/businesses/${storeId}/verify-passkey`
          : "/api/v1/stores/claim";
      const body =
        mode === "verify_open" && storeId
          ? { passkey: passkey.trim() }
          : storeId
          ? {
              store_id: storeId,
              passkey: passkey.trim(),
              ...(sourceStoreId ? { source_store_id: sourceStoreId } : {}),
            }
          : {
              store_identifier: storeIdentifier.trim(),
              passkey: passkey.trim(),
              ...(sourceStoreId ? { source_store_id: sourceStoreId } : {}),
            };
      const res = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      emitToastAlert({
        variant: "success",
        title: mode === "unlink" ? "Store Unlinked" : "Store Linked",
        message: data.message || (mode === "unlink" ? "Store unlinked." : "Store verified and linked to your account."),
      });
      onSuccess(data);
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: mode === "unlink" ? "Unlink Failed" : "Verification Failed",
        message: err instanceof Error ? err.message : "Could not verify Store OTP.",
      });
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!storeId && !storeIdentifier.trim()) {
      emitPopupAlert({
        variant: "warning",
        title: "Store Required",
        message: "Enter the Store #Code or Store Name.",
      });
      return;
    }
    if (!passkey.trim()) {
      emitPopupAlert({
        variant: "warning",
        title: "OTP Required",
        message: "Enter the 6-digit Store OTP to verify ownership.",
      });
      return;
    }
    if (mode === "unlink") {
      setConfirmUnlink({
        title: "Confirm Store Unlink?",
        message: `Unlink ${storeLabel || storeIdentifier.trim()}? Both stores will be separated and no longer share access.`,
        confirmLabel: "Yes, Unlink Store",
        variant: "danger",
        onConfirm: async () => {
          await executeSubmit();
        },
      });
      return;
    }
    await executeSubmit();
  }

  return (
    <div className="fixed inset-0 z-[75] bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-md max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 shadow-2xl p-5 space-y-4"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">{title}</h3>
            {subtitle && (
              <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-sm font-bold cursor-pointer"
          >
            ✕
          </button>
        </div>

        {storeLabel && (
          <div className="rounded-xl bg-indigo-50/70 dark:bg-indigo-950/30 border border-indigo-200 dark:border-indigo-800/60 px-3 py-2 text-xs font-bold text-indigo-900 dark:text-indigo-100">
            {storeLabel}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3">
          {!storeId && (
            <div>
              <label className="block text-[11px] font-extrabold uppercase text-gray-600 dark:text-slate-300 mb-1">
                Store #Code or Store Name
              </label>
              <input
                required
                value={storeIdentifier}
                onChange={(e) => setStoreIdentifier(e.target.value)}
                placeholder="e.g. #JIMMAROFMAIN5935 or Jimmarof Main Store"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
          )}

          <div>
            <label className="block text-[11px] font-extrabold uppercase text-gray-600 dark:text-slate-300 mb-1">
              6-Digit Store OTP
            </label>
            <PasswordInput
              preventAutofill
              value={passkey}
              onChange={(e) => setPasskey(e.target.value)}
              placeholder="Enter 6-digit Store OTP"
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono uppercase text-gray-900 dark:text-white"
            />
          </div>

          <div className="rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-gray-200 dark:border-slate-700 p-3 space-y-2">
            <p className="text-[11px] text-gray-600 dark:text-slate-300">
              Don&apos;t have the OTP handy? Send a fresh expiring 6-digit Store OTP directly to the rightful owner&apos;s email.
            </p>
            <button
              type="button"
              disabled={sendingEmail}
              onClick={() => void handleSendEmail()}
              className="px-3 py-1.5 rounded-lg bg-sky-100 dark:bg-sky-950/60 text-sky-800 dark:text-sky-200 border border-sky-200 dark:border-sky-700/60 text-[11px] font-extrabold cursor-pointer disabled:opacity-60"
            >
              <ButtonLoader
                busy={sendingEmail}
                busyText="Sending OTP..."
                idleText="Send OTP to Store Owner Email"
              />
            </button>
            {emailInfo && (
              <div className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 space-y-1">
                <div>{emailInfo}</div>
                {otpExpiresAt && (
                  <div className={remainingSec > 0 ? "font-mono text-indigo-700 dark:text-indigo-300" : "text-rose-600 dark:text-rose-400"}>
                    {remainingSec > 0
                      ? `Expires in ${formatCountdown(remainingSec)} remaining`
                      : "OTP expired — click Send OTP to request a fresh code."}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 text-xs font-bold cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
            >
              <ButtonLoader
                busy={submitting}
                busyText="Verifying..."
                idleText={confirmLabel || "Verify & Link Store"}
              />
            </button>
          </div>
        </form>
      </div>
      <ConfirmAlertModal
        dialog={confirmUnlink}
        busy={submitting}
        onClose={() => setConfirmUnlink(null)}
        onConfirm={async () => {
          if (!confirmUnlink) return;
          await confirmUnlink.onConfirm();
          setConfirmUnlink(null);
        }}
      />
    </div>
  );
}
