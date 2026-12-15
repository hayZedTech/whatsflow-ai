"use client";

import React, { useState } from "react";
import { apiFetch, setOwnerToken } from "../lib/auth";

interface LockScreenProps {
  isModal?: boolean;
  onUnlocked: () => Promise<void> | void;
  onCloseModal?: () => void;
}

export default function LockScreen({ isModal = false, onUnlocked, onCloseModal }: LockScreenProps) {
  const [authTab, setAuthTab] = useState<"passcode" | "signin" | "signup">("passcode");
  const [passcode, setPasscode] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError("");
    try {
      let res: Response;
      if (authTab === "signin") {
        res = await apiFetch("/api/v1/auth/login-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: email.trim(), password }),
        });
      } else if (authTab === "signup") {
        res = await apiFetch("/api/v1/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: email.trim(),
            password,
            full_name: fullName.trim(),
          }),
        });
      } else {
        if (!passcode.trim()) return;
        res = await apiFetch("/api/v1/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passcode: passcode.trim() }),
        });
      }
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Authentication failed");
      setOwnerToken(data.token);
      setPasscode("");
      setPassword("");
      if (onCloseModal) onCloseModal();
      void onUnlocked();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  }

  const card = (
    <div className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl p-6 sm:p-7 space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-emerald-600 flex items-center justify-center text-white font-black shadow-xs">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z"
              />
            </svg>
          </div>
          <div>
            <h2 className="text-lg font-extrabold text-gray-900 dark:text-white leading-tight">
              {isModal ? "Sign In or Unlock Workspace" : "WhatsFlow AI Protected"}
            </h2>
            <p className="text-xs text-gray-500 dark:text-slate-200 mt-0.5">
              Sign in with your account or enter the owner passcode to access live stores.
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

      <div className="grid grid-cols-3 bg-gray-100 dark:bg-slate-800 rounded-xl p-1 text-[11px] font-bold">
        {[
          { id: "passcode" as const, label: "Passcode" },
          { id: "signin" as const, label: "Email Sign In" },
          { id: "signup" as const, label: "Create Account" },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => {
              setAuthTab(t.id);
              setError("");
            }}
            className={`py-1.5 px-2 rounded-lg cursor-pointer transition ${
              authTab === t.id
                ? "bg-white dark:bg-slate-900 text-emerald-700 dark:text-emerald-300 shadow-2xs"
                : "text-gray-600 dark:text-slate-300"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <form onSubmit={handleSubmit} className="space-y-3.5">
        {authTab === "passcode" ? (
          <div>
            <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1.5">
              Owner Passcode
            </label>
            <input
              type="password"
              autoFocus
              value={passcode}
              onChange={(e) => setPasscode(e.target.value)}
              placeholder="Enter passcode..."
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-4 py-3 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
        ) : (
          <>
            {authTab === "signup" && (
              <div>
                <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">
                  Full Name
                </label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="e.g. Azeez Ololade"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>
            )}
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">
                Email Address
              </label>
              <input
                type="email"
                required
                autoFocus
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@business.com"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-gray-700 dark:text-slate-100 mb-1">
                Password {authTab === "signup" && "(min 6 chars)"}
              </label>
              <input
                type="password"
                required
                minLength={authTab === "signup" ? 6 : 1}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
          </>
        )}

        {error && (
          <div className="rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-500/40 px-3.5 py-2.5 text-xs font-semibold text-rose-700 dark:text-rose-200">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={
            loading ||
            (authTab === "passcode" ? !passcode.trim() : !email.trim() || !password)
          }
          className="w-full bg-emerald-600 hover:bg-emerald-700 text-white font-extrabold text-sm py-3 rounded-xl shadow-xs transition disabled:opacity-50 cursor-pointer"
        >
          {loading
            ? "Please wait..."
            : authTab === "signin"
            ? "Sign In"
            : authTab === "signup"
            ? "Create Account"
            : "Unlock Workspace"}
        </button>
      </form>
    </div>
  );

  if (isModal) {
    return (
      <div
        className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
        onClick={onCloseModal}
      >
        <div className="w-full max-w-md" onClick={(e) => e.stopPropagation()}>
          {card}
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-100 dark:bg-slate-950 flex flex-col items-center justify-center p-4">
      {card}
    </div>
  );
}
