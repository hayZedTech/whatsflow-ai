"use client";

import React, { useEffect, useState } from "react";
import { apiFetch, NotificationPrefs, setOwnerToken } from "../lib/auth";
import PasswordInput from "./PasswordInput";
import PhoneInput from "./PhoneInput";
import {
  ConfirmAlertModal,
  ConfirmDialogOptions,
  emitPopupAlert,
  emitToastAlert,
} from "./AlertSystem";
import { ButtonLoader, FormSkeleton } from "./Loaders";

interface AccountSettingsModalProps {
  open: boolean;
  onClose: () => void;
  onUpdated?: () => Promise<void> | void;
}

const DEFAULT_PREFS: NotificationPrefs = {
  notify_login: true,
  notify_new_business: true,
  notify_business_approved: true,
  notify_api_changes: true,
  notify_phone_changes: true,
  notify_account_security: true,
  notify_setup_help: true,
};

const PREF_ITEMS: { key: keyof NotificationPrefs; label: string; desc: string }[] = [
  { key: "notify_login", label: "Login Security Alerts", desc: "Receive an email every time your account signs in." },
  { key: "notify_new_business", label: "New Business Registered", desc: "Alerts when a new business workspace is created." },
  { key: "notify_business_approved", label: "Approvals & Activations", desc: "Notify when an account or business is approved." },
  { key: "notify_api_changes", label: "API Connected / Updated", desc: "Notify whenever Live Database APIs are saved or updated." },
  { key: "notify_phone_changes", label: "WhatsApp Number ID Changes", desc: "Notify when WhatsApp Phone ID or display number changes." },
  { key: "notify_account_security", label: "Profile, Email & Password Alerts", desc: "Notify when account details or password are updated." },
  { key: "notify_setup_help", label: "Setup Help & Escalation Alerts", desc: "Alerts for approval nudges and setup assistance tickets." },
];

export default function AccountSettingsModal({ open, onClose, onUpdated }: AccountSettingsModalProps) {
  const [tab, setTab] = useState<"profile" | "security" | "notifications">("profile");
  const [loading, setLoading] = useState(false);
  const [savingSection, setSavingSection] = useState<"profile" | "email" | "password" | null>(null);
  const [savingPrefs, setSavingPrefs] = useState(false);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogOptions | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!error) return;
    emitPopupAlert({ variant: "error", title: "Account Update Issue", message: error });
    setError("");
  }, [error]);

  useEffect(() => {
    if (!notice) return;
    emitToastAlert({ variant: "success", title: "Saved", message: notice });
    setNotice("");
  }, [notice]);

  const [email, setEmail] = useState("");
  const [pendingEmail, setPendingEmail] = useState<string | null>(null);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [initialPhone, setInitialPhone] = useState("");
  const [extraPhones, setExtraPhones] = useState<string[]>([]);
  const [role, setRole] = useState("");
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const [uploadingAvatar, setUploadingAvatar] = useState(false);
  const [confirmRemoveAvatar, setConfirmRemoveAvatar] = useState(false);
  const [emailVerified, setEmailVerified] = useState(true);
  const [isMaster, setIsMaster] = useState(false);

  const [newEmail, setNewEmail] = useState("");
  const [emailCurrentPassword, setEmailCurrentPassword] = useState("");

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");

  const [prefs, setPrefs] = useState<NotificationPrefs>(DEFAULT_PREFS);
  const [savedPrefs, setSavedPrefs] = useState<NotificationPrefs>(DEFAULT_PREFS);

  useEffect(() => {
    setAvatarFailed(false);
  }, [avatarUrl]);

  useEffect(() => {
    if (!open) {
      setNewEmail("");
      setEmailCurrentPassword("");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setConfirmRemoveAvatar(false);
      return;
    }
    let active = true;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    setLoading(true);
    setNotice("");
    setError("");
    apiFetch("/api/v1/account/me")
      .then(async (res) => {
        if (!res.ok) throw new Error("Failed loading account");
        return res.json();
      })
      .then((d) => {
        if (!active) return;
        setEmail(d.email || "");
        setPendingEmail(d.pending_email || null);
        setFullName(d.full_name || "");
        const loadedPhone = d.phone || "";
        setPhone(loadedPhone);
        setInitialPhone(loadedPhone);
        setExtraPhones(
          Array.isArray(d.extra_phones)
            ? d.extra_phones.filter((p: unknown): p is string => typeof p === "string" && p.trim().length > 0)
            : []
        );
        setRole(d.role || "");
        setAvatarUrl(d.avatar_url || null);
        setAvatarFailed(false);
        setEmailVerified(Boolean(d.email_verified));
        setIsMaster(Boolean(d.is_master));
        if (d.notification_prefs) {
          const loaded = { ...DEFAULT_PREFS, ...d.notification_prefs };
          setPrefs(loaded);
          setSavedPrefs(loaded);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load account.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      window.removeEventListener("keydown", onKey);
    };
  }, [open, onClose]);

  if (!open) return null;

  async function handleAvatarUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploadingAvatar(true);
    setNotice("");
    setError("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiFetch("/api/v1/account/avatar", { method: "POST", body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed uploading profile picture.");
      setAvatarUrl(data.avatar_url || null);
      setNotice("Profile picture updated cleanly.");
      if (onUpdated) await onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploadingAvatar(false);
    }
  }

  async function handleRemoveAvatar() {
    setUploadingAvatar(true);
    setNotice("");
    setError("");
    try {
      const res = await apiFetch("/api/v1/account/avatar", { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed removing profile picture.");
      setAvatarUrl(null);
      setNotice("Profile picture removed.");
      if (onUpdated) await onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Remove failed");
    } finally {
      setUploadingAvatar(false);
    }
  }

  async function performSaveProfile() {
    if (savingSection) return;
    const primaryDigits = phone.replace(/\D/g, "");
    const cleanExtras = Array.from(
      new Set(
        extraPhones
          .map((p) => p.trim())
          .filter((p) => p.replace(/\D/g, "").length >= 7 && p.replace(/\D/g, "") !== primaryDigits)
      )
    ).slice(0, 5);
    setSavingSection("profile");
    setNotice("");
    setError("");
    try {
      const res = await apiFetch("/api/v1/account/profile", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: fullName.trim(),
          phone: phone.trim(),
          extra_phones: cleanExtras,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed saving profile.");
      setInitialPhone(data.phone || phone.trim());
      if (Array.isArray(data.extra_phones)) setExtraPhones(data.extra_phones);
      setNotice("Profile details updated cleanly.");
      if (onUpdated) await onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSavingSection(null);
    }
  }

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    if (savingSection) return;
    const primaryDigits = phone.replace(/\D/g, "");
    if (primaryDigits.length < 7) {
      setError("A valid primary WhatsApp phone number is required so WhatsFlow AI can recognize you.");
      return;
    }
    const prevDigits = initialPhone.replace(/\D/g, "");
    if (prevDigits && primaryDigits !== prevDigits) {
      setConfirmDialog({
        variant: "warning",
        title: "Change Primary WhatsApp Number?",
        message:
          "Your WhatsApp phone number is what links your account, stores, businesses, and role to WhatsFlow's WhatsApp AI Brain. Changing your primary number will move AI recognition to the new number unless you keep the old number in Additional Phone Numbers below.",
        confirmLabel: "Yes, Update Number",
        onConfirm: performSaveProfile,
      });
      return;
    }
    await performSaveProfile();
  }

  async function requestEmailChange(e: React.FormEvent) {
    e.preventDefault();
    if (savingSection) return;
    setSavingSection("email");
    setNotice("");
    setError("");
    try {
      const res = await apiFetch("/api/v1/account/email-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ new_email: newEmail.trim(), current_password: emailCurrentPassword }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Email change request failed.");
      setPendingEmail(data.pending_email);
      setNewEmail("");
      setEmailCurrentPassword("");
      setNotice(data.message || "Confirmation email sent to your new address.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed requesting email change.");
    } finally {
      setSavingSection(null);
    }
  }

  async function savePassword(e: React.FormEvent) {
    e.preventDefault();
    if (savingSection) return;
    if (newPassword !== confirmPassword) {
      setError("New Password and Confirm Password do not match.");
      return;
    }
    setSavingSection("password");
    setNotice("");
    setError("");
    try {
      const res = await apiFetch("/api/v1/account/password", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
          confirm_password: confirmPassword,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed changing password.");
      if (data.token) setOwnerToken(data.token);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setNotice("Password changed cleanly.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Password change failed.");
    } finally {
      setSavingSection(null);
    }
  }

  const prefsDirty = PREF_ITEMS.some((item) => Boolean(prefs[item.key]) !== Boolean(savedPrefs[item.key]));

  function togglePref(key: keyof NotificationPrefs) {
    setPrefs((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  async function savePrefsPayload(targetPrefs: NotificationPrefs, successMsg = "Notification preferences saved.") {
    setSavingPrefs(true);
    setNotice("");
    setError("");
    try {
      const res = await apiFetch("/api/v1/account/notifications", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(targetPrefs),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not update preferences.");
      const updated = data.notification_prefs ? { ...DEFAULT_PREFS, ...data.notification_prefs } : targetPrefs;
      setPrefs(updated);
      setSavedPrefs(updated);
      setNotice(successMsg);
      if (onUpdated) await onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setSavingPrefs(false);
    }
  }

  function requestBulkPrefs(enableAll: boolean) {
    setConfirmDialog({
      title: enableAll ? "Enable All Email Alerts?" : "Disable All Email Alerts?",
      message: enableAll
        ? "Turn ON all optional platform email notifications for your account?"
        : "Turn OFF all optional platform email notifications for your account? Verification and password reset emails will still be sent for security.",
      confirmLabel: enableAll ? "Yes, Enable All" : "Yes, Disable All",
      variant: enableAll ? "emerald" : "warning",
      onConfirm: async () => {
        const nextPrefs = { ...prefs };
        for (const item of PREF_ITEMS) {
          nextPrefs[item.key] = enableAll;
        }
        await savePrefsPayload(
          nextPrefs,
          enableAll ? "All email alerts enabled." : "All email alerts disabled."
        );
      },
    });
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-lg max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700 shadow-2xl p-5 sm:p-6 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-gray-100 dark:border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-base font-extrabold text-gray-900 dark:text-white">My Account &amp; Email Alerts</h2>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-500/20 dark:text-indigo-200 dark:border-indigo-500/40">
                {role.replace(/_/g, " ") || "Account"}
              </span>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                  emailVerified
                    ? "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-500/20 dark:text-emerald-200"
                    : "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/20 dark:text-amber-200"
                }`}
              >
                {emailVerified ? "Email Confirmed" : "Email Unconfirmed"}
              </span>
            </div>
            <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">{email}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-xl font-bold px-2 cursor-pointer"
          >
            &times;
          </button>
        </div>

        <div className="grid grid-cols-3 gap-1.5 bg-gray-100 dark:bg-slate-800 p-1 rounded-2xl text-xs font-bold">
          {[
            { id: "profile" as const, label: "Profile" },
            { id: "security" as const, label: "Email & Password" },
            { id: "notifications" as const, label: "Email Alerts" },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                setTab(t.id);
                setNotice("");
                setError("");
              }}
              className={`py-2 px-2 rounded-xl transition-all active:scale-95 cursor-pointer ${
                tab === t.id
                  ? "bg-white dark:bg-slate-900 text-emerald-700 dark:text-emerald-300 shadow-xs"
                  : "text-gray-600 dark:text-slate-300"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {loading ? (
          <FormSkeleton lines={4} label="Loading your account details..." />
        ) : isMaster ? (
          <div className="rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-500/40 p-4 text-xs text-amber-900 dark:text-amber-200">
            You are signed in via Master Passcode. Create or sign in with your personal Super Admin email account in Admin Console to manage email alerts, password, and profile settings.
          </div>
        ) : tab === "profile" ? (
          <form onSubmit={saveProfile} className="space-y-3.5">
            <div className="flex items-center gap-3.5 p-3 rounded-2xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/40">
              <div className="relative w-14 h-14 shrink-0">
                {avatarUrl && !avatarFailed ? (
                  <img
                    src={avatarUrl}
                    alt={fullName || email}
                    onError={() => setAvatarFailed(true)}
                    className="w-14 h-14 rounded-full object-cover border-2 border-emerald-500/40"
                  />
                ) : (
                  <div className="w-14 h-14 rounded-full bg-gradient-to-br from-emerald-600 to-teal-700 text-white font-black text-lg flex items-center justify-center">
                    {(fullName || email || "WF").trim().slice(0, 2).toUpperCase()}
                  </div>
                )}
                {uploadingAvatar && (
                  <div className="absolute inset-0 rounded-full bg-slate-950/55 backdrop-blur-[1px] flex items-center justify-center">
                    <span className="w-5 h-5 rounded-full border-2 border-white border-t-transparent animate-spin" />
                  </div>
                )}
              </div>
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-extrabold text-gray-900 dark:text-white">Profile Picture</span>
                  {uploadingAvatar && (
                    <span className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 animate-pulse">
                      Uploading...
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <label
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold cursor-pointer ${
                      uploadingAvatar ? "opacity-75 pointer-events-none" : ""
                    }`}
                  >
                    {uploadingAvatar && (
                      <span className="w-3 h-3 rounded-full border-2 border-white border-t-transparent animate-spin" />
                    )}
                    <span>{uploadingAvatar ? "Uploading..." : avatarUrl ? "Change Photo" : "Upload Photo"}</span>
                    <input
                      type="file"
                      accept="image/png,image/jpeg,image/webp,image/gif"
                      disabled={uploadingAvatar}
                      onChange={handleAvatarUpload}
                      className="hidden"
                    />
                  </label>
                  {avatarUrl && (
                    <button
                      type="button"
                      disabled={uploadingAvatar}
                      onClick={() => setConfirmRemoveAvatar(true)}
                      className="px-2.5 py-1.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-200 text-[11px] font-bold cursor-pointer"
                    >
                      Remove
                    </button>
                  )}
                </div>
                {confirmRemoveAvatar && (
                  <div className="mt-2 p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-500/40 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="font-bold text-rose-900 dark:text-rose-200">Remove your profile picture?</span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setConfirmRemoveAvatar(false)}
                        className="px-2 py-1 rounded-lg bg-white dark:bg-slate-800 text-gray-700 dark:text-slate-200 font-bold cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        disabled={uploadingAvatar}
                        onClick={async () => {
                          setConfirmRemoveAvatar(false);
                          await handleRemoveAvatar();
                        }}
                        className="px-2.5 py-1 rounded-lg bg-rose-600 text-white font-bold cursor-pointer"
                      >
                        Yes, Remove
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Full Name</label>
              <input
                required
                minLength={2}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2 text-sm text-gray-900 dark:text-white"
              />
            </div>
            <div className="rounded-xl border border-amber-200 dark:border-amber-800/60 bg-amber-50/80 dark:bg-amber-950/30 p-3 text-[11px] leading-relaxed text-amber-900 dark:text-amber-200">
              <span className="font-extrabold">WhatsApp AI Brain Recognition:</span> Your primary and additional WhatsApp phone numbers link your identity, roles, and all stores/businesses to the WhatsApp AI. Think carefully before changing an existing number.
            </div>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">
                Primary WhatsApp Phone Number <span className="text-red-500">*</span>
              </label>
              <PhoneInput
                value={phone}
                onChange={(val) => setPhone(val)}
                placeholder="8012345678"
                inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2 text-sm text-gray-900 dark:text-white"
                selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold text-gray-900 dark:text-white shrink-0"
              />
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="block text-xs font-bold text-gray-700 dark:text-slate-200">
                  Additional WhatsApp Phone Numbers (Optional, up to 5)
                </label>
                {extraPhones.length < 5 && (
                  <button
                    type="button"
                    onClick={() => setExtraPhones((prev) => [...prev, ""])}
                    className="text-[11px] font-extrabold text-emerald-700 dark:text-emerald-400 hover:underline cursor-pointer"
                  >
                    + Add Phone Number
                  </button>
                )}
              </div>
              {extraPhones.length === 0 ? (
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  Add extra phone numbers if you message the WhatsApp AI from multiple lines.
                </p>
              ) : (
                <div className="space-y-2">
                  {extraPhones.map((ep, idx) => (
                    <div key={idx} className="flex items-center gap-2">
                      <div className="flex-1 min-w-0">
                        <PhoneInput
                          value={ep}
                          onChange={(val) =>
                            setExtraPhones((prev) => prev.map((item, i) => (i === idx ? val : item)))
                          }
                          placeholder="8012345678"
                          inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-sm text-gray-900 dark:text-white"
                          selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-1.5 text-xs font-semibold text-gray-900 dark:text-white shrink-0"
                        />
                      </div>
                      <button
                        type="button"
                        onClick={() => setExtraPhones((prev) => prev.filter((_, i) => i !== idx))}
                        className="px-2.5 py-1.5 rounded-lg text-[11px] font-bold text-red-600 dark:text-red-400 bg-red-50 dark:bg-red-950/30 hover:bg-red-100 dark:hover:bg-red-900/40 shrink-0 cursor-pointer"
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
            <button
              type="submit"
              disabled={savingSection === "profile" || uploadingAvatar}
              className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl text-xs font-extrabold transition-all active:scale-95 disabled:opacity-60 cursor-pointer flex items-center justify-center"
            >
              <ButtonLoader
                busy={savingSection === "profile"}
                busyText="Saving Profile..."
                idleText="Save Profile Details"
              />
            </button>
          </form>
        ) : tab === "security" ? (
          <div className="space-y-5">
            <form onSubmit={requestEmailChange} autoComplete="off" className="space-y-2.5 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
              <div className="text-xs font-extrabold text-gray-900 dark:text-white">Change Email Address</div>
              {pendingEmail && (
                <div className="text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                  Pending confirmation for: {pendingEmail}. Check that inbox to complete change.
                </div>
              )}
              <input
                type="email"
                name="acct_new_email"
                autoComplete="off"
                required
                value={newEmail}
                onChange={(e) => setNewEmail(e.target.value)}
                placeholder="New email address"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <PasswordInput
                required
                preventAutofill
                name="acct_email_confirm_pw"
                value={emailCurrentPassword}
                onChange={(e) => setEmailCurrentPassword(e.target.value)}
                placeholder="Current password to confirm"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <button
                type="submit"
                disabled={savingSection === "email"}
                className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold transition-all active:scale-95 cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader
                  busy={savingSection === "email"}
                  busyText="Sending Confirmation..."
                  idleText="Send Confirmation to New Email"
                />
              </button>
            </form>

            <form onSubmit={savePassword} autoComplete="off" className="space-y-2.5 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
              <div className="text-xs font-extrabold text-gray-900 dark:text-white">Change Password</div>
              <PasswordInput
                required
                preventAutofill
                name="acct_current_pw"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                placeholder="Current password"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <PasswordInput
                required
                preventAutofill
                name="acct_new_pw"
                autoComplete="new-password"
                minLength={8}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="New password (min 8 chars)"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <PasswordInput
                required
                preventAutofill
                name="acct_confirm_new_pw"
                autoComplete="new-password"
                minLength={8}
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Confirm new password"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <button
                type="submit"
                disabled={savingSection === "password"}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold transition-all active:scale-95 cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader
                  busy={savingSection === "password"}
                  busyText="Updating Password..."
                  idleText="Update Password"
                />
              </button>
            </form>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-[11px] text-gray-500 dark:text-slate-400">
                Toggle alerts below and click Save Changes when done. Verification and password reset emails stay active for security.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {prefsDirty && (
                  <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-extrabold">
                    Unsaved Changes
                  </span>
                )}
                <button
                  type="button"
                  disabled={savingPrefs}
                  onClick={() => requestBulkPrefs(true)}
                  className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-700/60 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                >
                  Enable All
                </button>
                <button
                  type="button"
                  disabled={savingPrefs}
                  onClick={() => requestBulkPrefs(false)}
                  className="px-2.5 py-1 rounded-lg bg-amber-50 dark:bg-amber-950/40 text-amber-800 dark:text-amber-200 border border-amber-200 dark:border-amber-700/60 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                >
                  Disable All
                </button>
              </div>
            </div>
            <div className="space-y-2.5">
              {PREF_ITEMS.map((item) => {
                const on = prefs[item.key];
                return (
                  <div
                    key={item.key}
                    className="flex items-center justify-between gap-3 rounded-2xl border border-gray-200 dark:border-slate-800 bg-gray-50/70 dark:bg-slate-800/50 p-3"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-bold text-gray-900 dark:text-white">{item.label}</div>
                      <div className="text-[11px] text-gray-500 dark:text-slate-400">{item.desc}</div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={on}
                      onClick={() => togglePref(item.key)}
                      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors duration-150 cursor-pointer ${
                        on ? "bg-emerald-600" : "bg-gray-300 dark:bg-slate-700"
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform duration-150 ${
                          on ? "translate-x-6" : "translate-x-1"
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
            <div className="flex justify-end pt-2 border-t border-gray-100 dark:border-slate-800">
              <button
                type="button"
                disabled={savingPrefs || !prefsDirty}
                onClick={() => void savePrefsPayload(prefs)}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
              >
                <ButtonLoader busy={savingPrefs} busyText="Saving..." idleText="Save Changes" />
              </button>
            </div>
          </div>
        )}
      </div>
      <ConfirmAlertModal
        dialog={confirmDialog}
        busy={savingPrefs || savingSection === "profile"}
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
