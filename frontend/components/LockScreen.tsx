"use client";

import React, { useEffect, useRef, useState } from "react";
import { API_BASE, apiFetch, AuthStatus, setOwnerToken } from "../lib/auth";
import PasswordInput from "./PasswordInput";
import PhoneInput from "./PhoneInput";
import { emitPopupAlert, emitToastAlert } from "./AlertSystem";
import { ButtonLoader } from "./Loaders";

interface LockScreenProps {
  isModal?: boolean;
  onUnlocked: (opts?: { isSuperAdmin?: boolean }) => Promise<void> | void;
  onCloseModal?: () => void;
  authStatus?: AuthStatus | null;
}

export default function LockScreen({ isModal = false, onUnlocked, onCloseModal, authStatus }: LockScreenProps) {
  const [view, setView] = useState<"signin" | "signup" | "forgot" | "reset" | "bootstrap">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [passcode, setPasscode] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [unverifiedEmail, setUnverifiedEmail] = useState<string | null>(null);
  const [upgradeLock, setUpgradeLock] = useState<{ businessName: string; detail: string } | null>(null);
  const handledTokenRef = useRef(false);
  const [underReviewModal, setUnderReviewModal] = useState<{ open: boolean; email: string; verified: boolean }>({
    open: false,
    email: "",
    verified: false,
  });
  const [fetchedAuthStatus, setFetchedAuthStatus] = useState<AuthStatus | null>(null);
  const [showSupportModal, setShowSupportModal] = useState(false);
  const [supportStep, setSupportStep] = useState<"choose" | "email">("choose");
  const [suppName, setSuppName] = useState("");
  const [suppEmail, setSuppEmail] = useState("");
  const [suppPhone, setSuppPhone] = useState("");
  const [suppTopic, setSuppTopic] = useState<"login_help" | "signup_help" | "verification_email" | "general">("login_help");
  const [suppMessage, setSuppMessage] = useState("");
  const [sendingSupport, setSendingSupport] = useState(false);

  const effectiveAuthStatus = authStatus ?? fetchedAuthStatus;
  const platInfo = effectiveAuthStatus?.platform_info;
  const supportWhatsAppRaw =
    platInfo?.support_whatsapp || effectiveAuthStatus?.admin_whatsapp_number || "";
  const supportWhatsAppDigits = supportWhatsAppRaw.replace(/\D/g, "");
  const supportEmailAddr = platInfo?.support_email || "";
  const platformWidgetKey = platInfo?.platform_widget_key || "";

  useEffect(() => {
    if (authStatus?.platform_info?.platform_widget_key) return;
    let cancelled = false;
    apiFetch("/api/v1/auth/status")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: AuthStatus | null) => {
        if (!cancelled && data) setFetchedAuthStatus(data);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [authStatus?.platform_info?.platform_widget_key]);

  useEffect(() => {
    if (isModal || !platformWidgetKey || typeof document === "undefined") return;
    const prev = document.getElementById("wf-login-widget-script");
    if (prev) prev.remove();
    const wObj = window as unknown as { __wfDestroyWidget?: () => void };
    if (typeof wObj.__wfDestroyWidget === "function") {
      wObj.__wfDestroyWidget();
    }
    const script = document.createElement("script");
    script.id = "wf-login-widget-script";
    script.src = `${API_BASE}/embed/widget.js`;
    script.setAttribute("data-key", platformWidgetKey);
    script.setAttribute("data-api", API_BASE);
    if (supportWhatsAppDigits) {
      script.setAttribute("data-wa", supportWhatsAppDigits);
    }
    script.async = true;
    document.body.appendChild(script);
    return () => {
      script.remove();
      const wClean = window as unknown as { __wfDestroyWidget?: () => void };
      if (typeof wClean.__wfDestroyWidget === "function") {
        wClean.__wfDestroyWidget();
      }
    };
  }, [isModal, platformWidgetKey, supportWhatsAppDigits]);

  async function handleSubmitSupport(e: React.FormEvent) {
    e.preventDefault();
    setSendingSupport(true);
    try {
      const res = await apiFetch("/api/v1/public/support", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: suppName.trim() || fullName.trim() || "WhatsFlow Visitor",
          email: suppEmail.trim() || email.trim(),
          phone: suppPhone.trim() || phone.trim(),
          topic: suppTopic,
          message: suppMessage.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not send support message.");
      setShowSupportModal(false);
      setSupportStep("choose");
      setSuppMessage("");
      emitToastAlert({
        variant: "success",
        title: "Support Message Sent",
        message: data.message || "Our support team received your message and will reply shortly.",
      });
    } catch (err) {
      emitPopupAlert({
        variant: "error",
        title: "Support Request Failed",
        message: err instanceof Error ? err.message : "Could not send your support request.",
      });
    } finally {
      setSendingSupport(false);
    }
  }

  useEffect(() => {
    if (!error) return;
    if (underReviewModal.open) {
      setError("");
      return;
    }
    emitPopupAlert({
      variant: upgradeLock ? "warning" : "error",
      title: upgradeLock ? `Plan Upgrade Required on ${upgradeLock.businessName}` : "Sign-In Alert",
      message: upgradeLock ? upgradeLock.detail : error,
      actionLabel: unverifiedEmail ? "Resend Confirmation Email" : undefined,
      onAction: unverifiedEmail ? async () => handleResendVerification(unverifiedEmail) : undefined,
    });
    setError("");
    setUpgradeLock(null);
  }, [error, upgradeLock, unverifiedEmail, underReviewModal.open]);

  useEffect(() => {
    if (!notice) return;
    if (unverifiedEmail) {
      emitPopupAlert({
        variant: "success",
        title: "Confirm Your Email",
        message: notice,
        actionLabel: "Resend Confirmation Email",
        onAction: async () => handleResendVerification(unverifiedEmail),
      });
    } else {
      emitToastAlert({ variant: "success", title: "Done", message: notice });
    }
    setNotice("");
  }, [notice, unverifiedEmail]);

  useEffect(() => {
    if (typeof window === "undefined" || handledTokenRef.current) return;
    const params = new URLSearchParams(window.location.search);
    const vTok = params.get("verify_token");
    const cTok = params.get("confirm_email_token");
    const rTok = params.get("reset_token");
    if (!vTok && !cTok && !rTok) return;
    handledTokenRef.current = true;

    if (vTok) {
      setLoading(true);
      apiFetch("/api/v1/auth/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: vTok }),
      })
        .then(async (res) => {
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || "Email verification failed.");
          if (data.under_review) {
            setUnderReviewModal({ open: true, email: data.email || "", verified: true });
          } else {
            setNotice(data.message || "Email confirmed! You can now sign in.");
          }
          window.history.replaceState({}, "", window.location.pathname);
        })
        .catch((err) => setError(err instanceof Error ? err.message : "Email verification failed."))
        .finally(() => setLoading(false));
    } else if (cTok) {
      setLoading(true);
      apiFetch("/api/v1/auth/confirm-email-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: cTok }),
      })
        .then(async (res) => {
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || "Could not confirm email change.");
          setNotice(data.message || "Your login email was updated. Please sign in.");
          window.history.replaceState({}, "", window.location.pathname);
        })
        .catch((err) => setError(err instanceof Error ? err.message : "Email confirmation failed."))
        .finally(() => setLoading(false));
    } else if (rTok) {
      setResetToken(rTok);
      setView("reset");
    }
  }, []);

  async function handleResendVerification(targetEmail: string) {
    if (!targetEmail || loading) return;
    setLoading(true);
    setError("");
    try {
      const res = await apiFetch("/api/v1/auth/resend-verification", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: targetEmail }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not resend email.");
      setNotice(data.message || "Confirmation email sent. Please check your inbox.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed sending email.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError("");
    setNotice("");
    setUnverifiedEmail(null);
    setUpgradeLock(null);

    try {
      if (view === "signin") {
        const res = await apiFetch("/api/v1/auth/login-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: email.trim(), password, portal: "owner" }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          if (data.code === "EMAIL_UNVERIFIED") {
            setUnverifiedEmail(data.email || email.trim());
          } else if (data.code === "UNDER_REVIEW") {
            setUnderReviewModal({ open: true, email: data.email || email.trim(), verified: true });
          } else if (data.code === "PLAN_UPGRADE_REQUIRED") {
            setUpgradeLock({
              businessName: data.partner_name || "your business platform",
              detail: data.detail || "Your current plan does not cover WhatsFlow AI.",
            });
          }
          throw new Error(data.detail || "Sign in failed.");
        }
        setOwnerToken(data.token);
        setPassword("");
        if (onCloseModal) onCloseModal();
        if (typeof window !== "undefined") {
          const params = new URLSearchParams(window.location.search);
          const pathname = window.location.pathname;
          if (!params.get("biz")) {
            if (data.is_super_admin && !pathname.startsWith("/admin")) {
              window.location.href = "/admin";
              return;
            }
            if (data.is_business_owner && !pathname.startsWith("/business") && !pathname.startsWith("/admin")) {
              window.location.href = "/business";
              return;
            }
          }
        }
        void onUnlocked({ isSuperAdmin: Boolean(data.is_super_admin) });
      } else if (view === "signup") {
        if (phone.replace(/\D/g, "").length < 7) {
          throw new Error("A valid WhatsApp phone number is required so WhatsFlow AI can recognize you.");
        }
        if (password !== confirmPassword) {
          throw new Error("Password and Confirm Password do not match.");
        }
        const res = await apiFetch("/api/v1/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            full_name: fullName.trim(),
            email: email.trim(),
            phone: phone.trim(),
            password,
            confirm_password: confirmPassword,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Sign up failed.");
        setUnverifiedEmail(email.trim());
        setPassword("");
        setConfirmPassword("");
        setView("signin");
        setNotice(
          data.message ||
            "Account created! Check your inbox and confirm your email address before Administration reviews and approves your account."
        );
      } else if (view === "forgot") {
        const res = await apiFetch("/api/v1/auth/forgot-password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: email.trim() }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed sending reset email.");
        setNotice(data.message || "Reset instructions sent to your email.");
        setView("signin");
      } else if (view === "reset") {
        if (password && password !== confirmPassword) {
          throw new Error("New Password and Confirm Password do not match.");
        }
        const res = await apiFetch("/api/v1/auth/reset-password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            token: resetToken,
            new_password: password || undefined,
            confirm_password: confirmPassword || undefined,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Reset failed.");
        setPassword("");
        setConfirmPassword("");
        if (typeof window !== "undefined") {
          window.history.replaceState({}, "", window.location.pathname);
        }
        setNotice(data.message || "Password confirmed and updated. You can sign in now.");
        setView("signin");
      } else if (view === "bootstrap") {
        const res = await apiFetch("/api/v1/admin/bootstrap", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            passcode: passcode.trim(),
            email: email.trim(),
            password,
            full_name: fullName.trim() || "Super Admin",
            role: "super_admin",
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Bootstrap failed.");
        setOwnerToken(data.token);
        if (typeof window !== "undefined") {
          window.location.href = "/admin";
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  }

  const card = (
    <div className="w-full max-w-md max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl p-6 sm:p-7 space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-emerald-600 to-teal-700 flex items-center justify-center text-white font-black shadow-md">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M8.625 9.75a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H8.25m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H12m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0h-.375m-13.5 3.01c0 1.6 1.123 2.994 2.707 3.227 1.087.16 2.185.283 3.293.369V21l4.184-4.183a1.14 1.14 0 01.778-.332 48.294 48.294 0 005.83-.498c1.585-.233 2.708-1.626 2.708-3.228V6.741c0-1.602-1.123-2.995-2.707-3.228A48.394 48.394 0 0012 3c-2.392 0-4.744.175-7.043.513C3.373 3.746 2.25 5.14 2.25 6.741v6.018z"
              />
            </svg>
          </div>
          <div>
            <h2 className="text-lg font-extrabold text-gray-900 dark:text-white leading-tight">
              WhatsFlow AI
            </h2>
            <p className="text-xs text-gray-500 dark:text-slate-300 mt-0.5">
              {view === "signup"
                ? "Create an account to launch your WhatsApp AI & Web Chatbox"
                : view === "forgot" || view === "reset"
                ? "Recover access to your WhatsFlow AI workspace"
                : "Sign in to manage your WhatsApp AI, Web Chatbox, catalogs & orders"}
            </p>
          </div>
        </div>
        {isModal && onCloseModal && (
          <button
            type="button"
            onClick={onCloseModal}
            className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-lg font-bold px-2 cursor-pointer"
          >
            &times;
          </button>
        )}
      </div>

      {(view === "signin" || view === "signup") && (
        <div className="grid grid-cols-2 bg-gray-100 dark:bg-slate-800 rounded-2xl p-1 text-xs font-extrabold">
          {[
            { id: "signin" as const, label: "Sign In" },
            { id: "signup" as const, label: "Create Account" },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                setView(t.id);
                setError("");
                setNotice("");
              }}
              className={`py-2 px-3 rounded-xl cursor-pointer transition-all active:scale-95 ${
                view === t.id
                  ? "bg-white dark:bg-slate-900 text-emerald-700 dark:text-emerald-300 shadow-xs"
                  : "text-gray-600 dark:text-slate-300"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-3">
        {view === "signup" && (
          <>
            <div className="rounded-xl bg-sky-50 dark:bg-sky-950/40 border border-sky-200 dark:border-sky-500/30 px-3 py-2 text-[11px] font-semibold text-sky-900 dark:text-sky-200">
              After sign up, confirm your email address first so Admin can review and approve your account. You will create your businesses right after approval.
            </div>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">Full Name *</label>
              <input
                type="text"
                required
                minLength={2}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="e.g. Adaeze Okafor"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
          </>
        )}

        {view === "bootstrap" && (
          <>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">Server Bootstrap Passcode *</label>
              <PasswordInput
                preventAutofill
                name="bootstrap_passcode"
                required
                value={passcode}
                onChange={(e) => setPasscode(e.target.value)}
                placeholder="OWNER_PASSCODE"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">Super Admin Name *</label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Super Admin"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm"
              />
            </div>
          </>
        )}

        {view !== "reset" && (
          <div>
            <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">Email Address *</label>
            <input
              type="email"
              required
              autoFocus={view === "signin"}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.com"
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
        )}

        {view === "signup" && (
          <div>
            <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">
              WhatsApp Phone Number <span className="text-red-500">*</span>
            </label>
            <PhoneInput
              value={phone}
              onChange={(val) => setPhone(val)}
              placeholder="8012345678"
              inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm"
              selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-2.5 text-xs font-semibold shrink-0"
            />
            <p className="mt-1 text-[11px] text-gray-500 dark:text-slate-400">
              Essential for WhatsFlow AI: this number links your account, roles, and all stores/businesses on WhatsApp.
            </p>
          </div>
        )}

        {(view === "signin" || view === "signup" || view === "reset" || view === "bootstrap") && (
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100">
                {view === "reset" ? "New Password (optional if confirming emailed temp password)" : "Password *"}
              </label>
              {view === "signin" && (
                <button
                  type="button"
                  onClick={() => {
                    setView("forgot");
                    setError("");
                    setNotice("");
                  }}
                  className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                >
                  Forgot Password?
                </button>
              )}
            </div>
            <PasswordInput
              required={view !== "reset"}
              minLength={view === "signin" ? 1 : 8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={
                view === "reset"
                  ? "Enter new password (min 8 chars)..."
                  : view === "signup" || view === "bootstrap"
                  ? "Enter password (min 8 chars)..."
                  : "Enter password..."
              }
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
        )}

        {(view === "signup" || view === "reset") && (
          <div>
            <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">
              Confirm Password {view === "signup" ? "*" : ""}
            </label>
            <PasswordInput
              required={view === "signup"}
              minLength={view === "signup" ? 8 : undefined}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Re-enter password..."
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
        )}

        <button
          type="submit"
          disabled={loading}
          className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-3 rounded-xl text-sm font-extrabold transition-all active:scale-95 shadow-sm disabled:opacity-50 cursor-pointer"
        >
          <ButtonLoader
            busy={loading}
            busyText={
              view === "signin"
                ? "Signing In..."
                : view === "signup"
                ? "Creating Account..."
                : view === "forgot"
                ? "Sending Email..."
                : view === "reset"
                ? "Updating Password..."
                : "Setting Up..."
            }
            idleText={
              view === "signin"
                ? "Sign In"
                : view === "signup"
                ? "Create Account"
                : view === "forgot"
                ? "Send Reset Email"
                : view === "reset"
                ? "Confirm Password Reset"
                : "Create Super Admin"
            }
          />
        </button>

        {(view === "forgot" || view === "reset" || view === "bootstrap") && (
          <button
            type="button"
            onClick={() => {
              setView("signin");
              setError("");
            }}
            className="w-full text-center text-xs font-bold text-gray-500 hover:text-gray-900 dark:text-slate-300 cursor-pointer"
          >
            Back to Sign In
          </button>
        )}
      </form>

      {effectiveAuthStatus?.has_super_admin === false && view !== "bootstrap" && (
        <div className="pt-2 border-t border-gray-100 dark:border-slate-800 text-center">
          <button
            type="button"
            onClick={() => setView("bootstrap")}
            className="text-[11px] font-bold text-indigo-600 dark:text-indigo-300 hover:underline cursor-pointer"
          >
            First-Time Setup: Create Super Admin Account
          </button>
        </div>
      )}

      <div className="pt-2 border-t border-gray-100 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <a
          href="/downloads"
          className="font-bold text-slate-600 dark:text-slate-300 hover:text-emerald-700 dark:hover:text-emerald-300 hover:underline"
        >
          Get Android, iPhone &amp; PC App
        </a>
        <button
          type="button"
          onClick={() => {
            setSupportStep("choose");
            setSuppEmail((prev) => prev || email.trim());
            setSuppName((prev) => prev || fullName.trim());
            setSuppPhone((prev) => prev || phone.trim());
            setSuppTopic(view === "signup" ? "signup_help" : "login_help");
            setShowSupportModal(true);
          }}
          className="font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
        >
          Contact Support
        </button>
      </div>
    </div>
  );

  const waSupportHref = supportWhatsAppDigits
    ? `https://wa.me/${supportWhatsAppDigits}?text=${encodeURIComponent(
        `Hello WhatsFlow Support, I need help with ${
          view === "signup" ? "signing up" : "signing in"
        }${email.trim() ? ` (${email.trim()})` : ""}.`
      )}`
    : "";

  const supportModal = showSupportModal ? (
    <div className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700 shadow-2xl p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-base font-extrabold text-gray-900 dark:text-white">Contact WhatsFlow Support</h3>
            <p className="text-xs text-gray-500 dark:text-slate-300 mt-0.5">
              Choose how you&apos;d like to reach us for login, sign-up, or account help.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowSupportModal(false)}
            className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-lg font-bold px-2 cursor-pointer"
            aria-label="Close support dialog"
          >
            &times;
          </button>
        </div>

        {supportStep === "choose" ? (
          <div className="space-y-2.5">
            {waSupportHref ? (
              <a
                href={waSupportHref}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setShowSupportModal(false)}
                className="w-full flex items-center justify-between gap-3 rounded-2xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50 dark:bg-emerald-950/40 hover:bg-emerald-100/80 dark:hover:bg-emerald-900/50 p-3.5 text-left transition-colors"
              >
                <div>
                  <div className="text-xs font-extrabold text-emerald-900 dark:text-emerald-200">
                    Message on WhatsApp
                  </div>
                  <div className="text-[11px] text-emerald-700 dark:text-emerald-300 mt-0.5">
                    Chat directly with support on WhatsApp for fast help
                  </div>
                </div>
                <span className="text-xs font-extrabold text-emerald-700 dark:text-emerald-300 shrink-0">
                  Open &rarr;
                </span>
              </a>
            ) : (
              <div className="rounded-2xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/60 p-3.5 text-[11px] text-gray-500 dark:text-slate-400">
                Direct WhatsApp support number is not configured yet — send an email message below and our team will respond promptly.
              </div>
            )}

            <button
              type="button"
              onClick={() => setSupportStep("email")}
              className="w-full flex items-center justify-between gap-3 rounded-2xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/80 dark:bg-indigo-950/40 hover:bg-indigo-100/80 dark:hover:bg-indigo-900/50 p-3.5 text-left cursor-pointer transition-colors"
            >
              <div>
                <div className="text-xs font-extrabold text-indigo-900 dark:text-indigo-200">
                  Send Support Email / Message
                </div>
                <div className="text-[11px] text-indigo-700 dark:text-indigo-300 mt-0.5">
                  Send your issue straight to our support inbox{supportEmailAddr ? ` (${supportEmailAddr})` : ""}
                </div>
              </div>
              <span className="text-xs font-extrabold text-indigo-700 dark:text-indigo-300 shrink-0">
                Write &rarr;
              </span>
            </button>

            {supportEmailAddr && (
              <div className="text-center pt-1">
                <a
                  href={`mailto:${encodeURIComponent(supportEmailAddr)}?subject=${encodeURIComponent("WhatsFlow Support Request")}`}
                  className="text-[11px] font-bold text-gray-500 dark:text-slate-400 hover:underline"
                >
                  Or open your default mail app ({supportEmailAddr})
                </a>
              </div>
            )}
          </div>
        ) : (
          <form onSubmit={handleSubmitSupport} className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">Your Name *</label>
                <input
                  type="text"
                  required
                  minLength={2}
                  value={suppName}
                  onChange={(e) => setSuppName(e.target.value)}
                  placeholder="Full name"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">Email Address *</label>
                <input
                  type="email"
                  required
                  value={suppEmail}
                  onChange={(e) => setSuppEmail(e.target.value)}
                  placeholder="you@example.com"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">Phone / WhatsApp (Optional)</label>
                <input
                  type="text"
                  value={suppPhone}
                  onChange={(e) => setSuppPhone(e.target.value)}
                  placeholder="+23480..."
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">Issue Type</label>
                <select
                  value={suppTopic}
                  onChange={(e) =>
                    setSuppTopic(e.target.value as "login_help" | "signup_help" | "verification_email" | "general")
                  }
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                >
                  <option value="login_help">Can&apos;t Sign In</option>
                  <option value="signup_help">Sign Up / Approval Help</option>
                  <option value="verification_email">Verification Email Issue</option>
                  <option value="general">General Question</option>
                </select>
              </div>
            </div>
            <div>
              <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">Message *</label>
              <textarea
                rows={3}
                required
                minLength={5}
                value={suppMessage}
                onChange={(e) => setSuppMessage(e.target.value)}
                placeholder="Briefly describe the issue you ran into..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                type="button"
                onClick={() => setSupportStep("choose")}
                className="text-xs font-bold text-gray-500 hover:text-gray-800 dark:text-slate-300 cursor-pointer"
              >
                &larr; Back
              </button>
              <button
                type="submit"
                disabled={sendingSupport}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader busy={sendingSupport} busyText="Sending..." idleText="Send Support Message" />
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  ) : null;

  const reviewModal = underReviewModal.open ? (
    <div className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-amber-200 dark:border-amber-500/40 shadow-2xl p-6 space-y-4 text-center">
        <div className="w-12 h-12 rounded-2xl bg-amber-100 dark:bg-amber-500/20 text-amber-600 dark:text-amber-300 flex items-center justify-center mx-auto font-black text-xl">
          &#9203;
        </div>
        <h3 className="text-lg font-extrabold text-gray-900 dark:text-white">Account Under Review</h3>
        <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">
          Your email (<span className="font-bold text-gray-900 dark:text-white">{underReviewModal.email}</span>) is confirmed, and your account is currently awaiting review and approval. You will receive an email as soon as your account is approved.
        </p>
        <button
          type="button"
          onClick={() => setUnderReviewModal({ open: false, email: "", verified: true })}
          className="w-full bg-slate-900 hover:bg-slate-800 dark:bg-emerald-600 dark:hover:bg-emerald-700 text-white py-2.5 rounded-xl text-xs font-extrabold cursor-pointer"
        >
          Got It
        </button>
      </div>
    </div>
  ) : null;

  if (isModal) {
    return (
      <>
        <div className="fixed inset-0 z-40 bg-slate-950/65 backdrop-blur-xs flex items-center justify-center p-4">
          {card}
        </div>
        {reviewModal}
        {supportModal}
      </>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-emerald-50/30 to-slate-100 dark:from-slate-950 dark:via-slate-900 dark:to-slate-950 flex flex-col items-center justify-center p-4">
      {card}
      {reviewModal}
      {supportModal}
    </div>
  );
}
