"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { emitToastAlert } from "../../components/AlertSystem";
import PortalCopilot from "../../components/PortalCopilot";
import type { BeforeInstallPromptEvent } from "../../components/PwaBridge";

type DetectedOs = "windows" | "android" | "ios" | "mac" | "other";

const DEFAULT_APK_URL = "/downloads/WhatsFlow.apk";
const DEFAULT_WINDOWS_URL =
  process.env.NEXT_PUBLIC_WINDOWS_INSTALLER_URL ||
  "https://github.com/hayZedTech/whatsflow-ai/releases/latest/download/WhatsFlow-Setup.exe";

function formatBytes(rawBytes: number): string {
  if (!Number.isFinite(rawBytes) || rawBytes <= 0) return "";
  const mb = rawBytes / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(rawBytes / 1024))} KB`;
}

function formatDateHeader(raw: string | null): string {
  if (!raw) return "";
  const dt = new Date(raw);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export default function DownloadsPage() {
  const [detectedOs, setDetectedOs] = useState<DetectedOs>("android");
  const [publicOrigin, setPublicOrigin] = useState("https://whatsflow-ai-auto.vercel.app");
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [apkReady, setApkReady] = useState(false);
  const [apkSize, setApkSize] = useState("~5.5 MB");
  const [apkUpdated, setApkUpdated] = useState("Latest Release");
  const [showQrModal, setShowQrModal] = useState(false);
  const [showAndroidGuide, setShowAndroidGuide] = useState(false);
  const [showIosGuide, setShowIosGuide] = useState(false);
  const [showDesktopGuide, setShowDesktopGuide] = useState(false);
  const [openFaq, setOpenFaq] = useState<number | null>(0);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (/^https?:\/\/(?!localhost\b|127\.0\.0\.1\b)/i.test(window.location.origin)) {
      setPublicOrigin(window.location.origin);
    }
    const ua = (window.navigator.userAgent || "").toLowerCase();
    if (ua.includes("android")) setDetectedOs("android");
    else if (ua.includes("iphone") || ua.includes("ipad") || ua.includes("ipod")) setDetectedOs("ios");
    else if (ua.includes("win")) setDetectedOs("windows");
    else if (ua.includes("mac")) setDetectedOs("mac");
    else setDetectedOs("other");

    if (window.__whatsflowDeferredPrompt) {
      setDeferredPrompt(window.__whatsflowDeferredPrompt);
    }

    const onReady = () => {
      if (window.__whatsflowDeferredPrompt) {
        setDeferredPrompt(window.__whatsflowDeferredPrompt);
      }
    };
    window.addEventListener("whatsflow-pwa-ready", onReady);

    fetch(DEFAULT_APK_URL, { method: "HEAD", cache: "no-cache" })
      .then((res) => {
        if (!res.ok) return;
        setApkReady(true);
        const len = Number(res.headers.get("content-length") || "0");
        if (len > 0) setApkSize(formatBytes(len));
        const dStr = formatDateHeader(res.headers.get("last-modified"));
        if (dStr) setApkUpdated(dStr);
      })
      .catch(() => {});

    return () => {
      window.removeEventListener("whatsflow-pwa-ready", onReady);
    };
  }, []);

  const fullApkUrl = `${publicOrigin}${DEFAULT_APK_URL}`;

  async function handleInstantInstall(fallbackTarget: "android" | "desktop") {
    const promptEvt = deferredPrompt || window.__whatsflowDeferredPrompt;
    if (promptEvt) {
      try {
        await promptEvt.prompt();
        const choice = await promptEvt.userChoice;
        if (choice.outcome === "accepted") {
          window.__whatsflowDeferredPrompt = null;
          setDeferredPrompt(null);
          emitToastAlert({
            variant: "success",
            title: "WhatsFlow Installed",
            message: "WhatsFlow AI is now installed on your device!",
          });
          return;
        }
      } catch {
        // Fall through to manual browser install instructions
      }
    }
    if (fallbackTarget === "android") setShowAndroidGuide(true);
    else setShowDesktopGuide(true);
  }

  function copyLink(url: string, label: string) {
    if (navigator?.clipboard?.writeText) {
      void navigator.clipboard.writeText(url);
      emitToastAlert({
        variant: "success",
        title: "Link Copied",
        message: `${label} link copied so you can paste or share on WhatsApp.`,
      });
    }
  }

  const faqs = [
    {
      q: "What is the difference between Instant Install and downloading the APK?",
      a: "Instant Install adds WhatsFlow directly from Chrome or Safari onto your phone or PC in seconds, with zero download prompts and automatic live updates. The standalone Android APK is ideal if you want to send a single WhatsFlow.apk file to phones on WhatsApp without opening a browser store.",
    },
    {
      q: "How do I install WhatsFlow.apk on an Android phone?",
      a: "Download WhatsFlow.apk and tap it from your Notifications or Files app. If Android asks to allow 'Install unknown apps' for Chrome or Files, toggle it ON once and tap Install.",
    },
    {
      q: "How do iPhone and iPad users install WhatsFlow without the App Store?",
      a: "Open this page in Safari on your iPhone/iPad, tap 'Install on iPhone (Instant)', then tap Safari's Share button and select 'Add to Home Screen'. WhatsFlow opens full-screen with its emerald icon and stays up to date automatically.",
    },
    {
      q: "How does the Windows Desktop installer work?",
      a: "Download WhatsFlow-Setup.exe to install WhatsFlow on Windows 10/11 with Desktop & Start Menu shortcuts — or click Instant Desktop Install in Chrome/Edge to install immediately with zero installer file.",
    },
  ];

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-gray-900 dark:text-slate-100">
      {/* Top Navbar */}
      <nav className="sticky top-0 z-40 bg-slate-900/95 backdrop-blur border-b border-slate-800 text-white px-4 sm:px-6 py-3.5">
        <div className="max-w-6xl mx-auto flex items-center justify-between gap-3">
          <Link href="/" className="flex items-center gap-2.5">
            <img
              src="/icon-192.png?v=2"
              alt="WhatsFlow AI"
              className="w-9 h-9 rounded-xl shadow-sm"
            />
            <div>
              <div className="flex items-center gap-2">
                <span className="font-black text-base tracking-tight">WhatsFlow AI</span>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-emerald-600 text-white">
                  Apps Hub
                </span>
              </div>
              <p className="text-[11px] text-slate-400">Mobile, iOS &amp; Desktop Installers</p>
            </div>
          </Link>

          <div className="flex items-center gap-2.5 text-xs font-bold">
            <Link
              href="/"
              className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white transition"
            >
              Open Web App
            </Link>
            <Link
              href="/business"
              className="hidden sm:inline-block px-3.5 py-2 rounded-xl bg-white/10 hover:bg-white/20 text-white border border-white/15 transition"
            >
              Business Portal
            </Link>
          </div>
        </div>
      </nav>

      {/* Hero Section */}
      <header className="bg-gradient-to-br from-slate-900 via-slate-950 to-emerald-950 text-white py-12 sm:py-16 px-4 sm:px-6 border-b border-slate-800">
        <div className="max-w-4xl mx-auto text-center space-y-5">
          <span className="inline-flex items-center gap-2 px-3.5 py-1 rounded-full bg-emerald-500/15 border border-emerald-400/30 text-emerald-200 text-[11px] font-bold uppercase tracking-wider">
            Zero App Store Hassle • Instant &amp; Standalone Builds
          </span>
          <h1 className="text-3xl sm:text-5xl font-black tracking-tight leading-tight">
            Install WhatsFlow AI on
            <span className="block bg-gradient-to-r from-emerald-400 via-teal-300 to-white bg-clip-text text-transparent">
              Android, iPhone &amp; Desktop
            </span>
          </h1>
          <p className="text-sm sm:text-base text-slate-300 max-w-2xl mx-auto leading-relaxed">
            Use one-tap Touch &amp; Go installation straight from your browser, or download the standalone Android APK and Windows desktop installer to share with your team.
          </p>

          {/* Auto-detected primary device card */}
          <div className="mt-6 bg-white/10 backdrop-blur-md border border-white/15 rounded-3xl p-5 sm:p-6 max-w-2xl mx-auto text-left flex flex-col sm:flex-row items-center justify-between gap-4 shadow-2xl">
            <div className="flex items-center gap-3.5">
              <img
                src="/icon-192.png?v=2"
                alt="WhatsFlow App Icon"
                className="w-14 h-14 rounded-2xl shadow-lg shrink-0"
              />
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[10px] font-extrabold uppercase tracking-wider text-emerald-300">
                    Recommended For Your Device
                  </span>
                  <span className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-200 text-[10px] font-bold">
                    {detectedOs === "ios" || detectedOs === "mac"
                      ? "Apple Safari Instant App"
                      : detectedOs === "android"
                      ? `Android Instant + APK (${apkSize})`
                      : "Windows Desktop + Instant App"}
                  </span>
                </div>
                <h2 className="text-lg font-extrabold text-white mt-0.5">
                  {detectedOs === "ios" || detectedOs === "mac"
                    ? "WhatsFlow AI for iPhone & iPad"
                    : detectedOs === "android"
                    ? "WhatsFlow AI for Android"
                    : "WhatsFlow AI for Windows PC"}
                </h2>
                <p className="text-xs text-slate-300">
                  Full-screen app experience with auto-updates • Updated {apkUpdated}
                </p>
              </div>
            </div>

            <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto shrink-0">
              {detectedOs === "ios" || detectedOs === "mac" ? (
                <button
                  type="button"
                  onClick={() => setShowIosGuide(true)}
                  className="px-5 py-3 rounded-2xl bg-white text-slate-900 hover:bg-slate-100 text-xs font-extrabold cursor-pointer transition shadow-md"
                >
                  Install on iPhone (Instant)
                </button>
              ) : detectedOs === "android" ? (
                <>
                  <button
                    type="button"
                    onClick={() => void handleInstantInstall("android")}
                    className="px-4 py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-extrabold cursor-pointer transition shadow-md"
                  >
                    Install Instant
                  </button>
                  <a
                    href={DEFAULT_APK_URL}
                    download="WhatsFlow.apk"
                    className="px-4 py-3 rounded-2xl bg-white/15 hover:bg-white/25 text-white border border-white/25 text-xs font-bold text-center transition"
                  >
                    Download .APK ({apkSize})
                  </a>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={() => void handleInstantInstall("desktop")}
                    className="px-4 py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-extrabold cursor-pointer transition shadow-md"
                  >
                    Install Instant
                  </button>
                  <a
                    href={DEFAULT_WINDOWS_URL}
                    target="_blank"
                    rel="noreferrer"
                    className="px-4 py-3 rounded-2xl bg-white/15 hover:bg-white/25 text-white border border-white/25 text-xs font-bold text-center transition"
                  >
                    Windows .EXE
                  </a>
                </>
              )}
            </div>
          </div>
        </div>
      </header>

      {/* Platform Cards */}
      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-12 space-y-12">
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* ANDROID */}
          <div className="bg-white dark:bg-slate-900 rounded-3xl border-2 border-emerald-500/40 p-6 sm:p-7 shadow-sm flex flex-col justify-between space-y-6">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="px-3 py-1 rounded-full bg-emerald-100 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-200 text-xs font-extrabold">
                  Android Mobile
                </span>
                <span className="text-[11px] font-mono text-gray-500 dark:text-slate-400">
                  {apkReady ? apkSize : "Ready"}
                </span>
              </div>
              <h3 className="text-xl font-black">Android Instant &amp; APK</h3>
              <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">
                Install instantaneously in Chrome without downloading an installer, or share the standalone <strong>WhatsFlow.apk</strong> file directly on WhatsApp.
              </p>
              <ul className="space-y-2 text-xs text-gray-700 dark:text-slate-300 pt-2">
                <li>• Full-screen WhatsFlow experience without browser URL bars</li>
                <li>• Automatic live UI updates whenever new features ship</li>
                <li>• Supports voice notes, image uploads &amp; PDF/Excel/CSV shares</li>
              </ul>
            </div>

            <div className="space-y-2.5 pt-4 border-t border-gray-100 dark:border-slate-800">
              <button
                type="button"
                onClick={() => void handleInstantInstall("android")}
                className="w-full py-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer transition"
              >
                Install on Android (Touch &amp; Go)
              </button>
              <a
                href={DEFAULT_APK_URL}
                download="WhatsFlow.apk"
                className="block w-full py-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 hover:bg-emerald-100 dark:hover:bg-emerald-900/50 text-emerald-800 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-700/50 text-xs font-bold text-center transition"
              >
                Download Standalone APK ({apkSize})
              </a>
              <div className="flex items-center justify-between text-[11px] pt-1">
                <button
                  type="button"
                  onClick={() => setShowQrModal(true)}
                  className="font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                >
                  Scan QR with Phone
                </button>
                <button
                  type="button"
                  onClick={() => copyLink(fullApkUrl, "Android APK")}
                  className="font-semibold text-gray-500 dark:text-slate-400 hover:underline cursor-pointer"
                >
                  Copy APK Link
                </button>
              </div>
            </div>
          </div>

          {/* IOS */}
          <div className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 sm:p-7 shadow-sm flex flex-col justify-between space-y-6">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="px-3 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 text-xs font-extrabold">
                  iPhone &amp; iPad
                </span>
                <span className="text-[11px] font-mono text-gray-500 dark:text-slate-400">
                  Safari Instant
                </span>
              </div>
              <h3 className="text-xl font-black">Apple iOS (Zero Store Wait)</h3>
              <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">
                Install WhatsFlow straight onto any iPhone or iPad Home Screen directly from Safari in 15 seconds — no App Store download required.
              </p>
              <ul className="space-y-2 text-xs text-gray-700 dark:text-slate-300 pt-2">
                <li>• Dedicated WhatsFlow Home Screen icon &amp; splash screen</li>
                <li>• Full-screen standalone mode without Safari tabs</li>
                <li>• Always stays synced with the latest live release automatically</li>
              </ul>
            </div>

            <div className="space-y-2.5 pt-4 border-t border-gray-100 dark:border-slate-800">
              <button
                type="button"
                onClick={() => setShowIosGuide(true)}
                className="w-full py-3 rounded-xl bg-slate-900 dark:bg-white hover:bg-slate-800 dark:hover:bg-slate-200 text-white dark:text-slate-900 text-xs font-extrabold cursor-pointer transition"
              >
                Install on iPhone / iPad (Instant)
              </button>
              <button
                type="button"
                onClick={() => copyLink(`${publicOrigin}/downloads`, "WhatsFlow Downloads")}
                className="w-full py-2.5 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-slate-200 text-xs font-bold cursor-pointer transition"
              >
                Copy Link for iPhone Safari
              </button>
            </div>
          </div>

          {/* DESKTOP WINDOWS */}
          <div className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 sm:p-7 shadow-sm flex flex-col justify-between space-y-6">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="px-3 py-1 rounded-full bg-sky-100 dark:bg-sky-950/60 text-sky-800 dark:text-sky-200 text-xs font-extrabold">
                  Windows &amp; Desktop
                </span>
                <span className="text-[11px] font-mono text-gray-500 dark:text-slate-400">
                  Win 10 / 11 (x64)
                </span>
              </div>
              <h3 className="text-xl font-black">Desktop App (.EXE &amp; Instant)</h3>
              <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">
                Run WhatsFlow in its own standalone desktop window with Start Menu &amp; Desktop shortcuts and native save dialogs for exports.
              </p>
              <ul className="space-y-2 text-xs text-gray-700 dark:text-slate-300 pt-2">
                <li>• Dedicated Windows installer (<span className="font-mono">WhatsFlow-Setup.exe</span>)</li>
                <li>• One-click Chrome / Edge Desktop Instant App option</li>
                <li>• Clean PDF, Excel &amp; CSV report file saving</li>
              </ul>
            </div>

            <div className="space-y-2.5 pt-4 border-t border-gray-100 dark:border-slate-800">
              <a
                href={DEFAULT_WINDOWS_URL}
                target="_blank"
                rel="noreferrer"
                className="block w-full py-3 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold text-center transition"
              >
                Download Windows Installer (.EXE)
              </a>
              <button
                type="button"
                onClick={() => void handleInstantInstall("desktop")}
                className="w-full py-2.5 rounded-xl bg-sky-50 dark:bg-sky-950/40 hover:bg-sky-100 dark:hover:bg-sky-900/50 text-sky-800 dark:text-sky-200 border border-sky-200 dark:border-sky-700/50 text-xs font-bold cursor-pointer transition"
              >
                Install Instant Desktop App
              </button>
              <div className="flex justify-end text-[11px] pt-1">
                <button
                  type="button"
                  onClick={() => copyLink(DEFAULT_WINDOWS_URL, "Windows Installer")}
                  className="font-semibold text-sky-700 dark:text-sky-300 hover:underline cursor-pointer"
                >
                  Copy Windows Link
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* FAQ */}
        <section className="max-w-3xl mx-auto space-y-3">
          <h2 className="text-xl font-black text-center">Installation Questions</h2>
          {faqs.map((item, idx) => (
            <div
              key={item.q}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden"
            >
              <button
                type="button"
                onClick={() => setOpenFaq(openFaq === idx ? null : idx)}
                className="w-full px-5 py-4 text-left flex items-center justify-between gap-4 text-xs sm:text-sm font-extrabold cursor-pointer"
              >
                <span>{item.q}</span>
                <span className="text-gray-400">{openFaq === idx ? "−" : "+"}</span>
              </button>
              {openFaq === idx && (
                <div className="px-5 pb-4 text-xs text-gray-600 dark:text-slate-300 leading-relaxed border-t border-gray-100 dark:border-slate-800 pt-3">
                  {item.a}
                </div>
              )}
            </div>
          ))}
        </section>
      </main>

      {/* QR Code Modal */}
      {showQrModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowQrModal(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 text-center space-y-4 shadow-2xl"
          >
            <h3 className="text-base font-extrabold">Scan to Download WhatsFlow.apk</h3>
            <p className="text-xs text-gray-500 dark:text-slate-400">
              Point any Android camera at the QR code below to download directly.
            </p>
            <div className="inline-block p-3 rounded-2xl bg-slate-50 border border-slate-200">
              <img
                src={`https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=${encodeURIComponent(fullApkUrl)}`}
                alt="QR Code for WhatsFlow APK"
                className="w-44 h-44"
              />
            </div>
            <div className="flex flex-col gap-2">
              <a
                href={DEFAULT_APK_URL}
                download="WhatsFlow.apk"
                className="w-full py-2.5 rounded-xl bg-emerald-600 text-white text-xs font-extrabold"
              >
                Download APK Directly
              </a>
              <button
                type="button"
                onClick={() => setShowQrModal(false)}
                className="w-full py-2 text-xs font-bold text-gray-500 dark:text-slate-400 cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* iOS Instant Modal */}
      {showIosGuide && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowIosGuide(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 space-y-4 shadow-2xl"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[10px] font-extrabold uppercase">
                  Instant Setup • Auto-Updating
                </span>
                <h3 className="text-base font-extrabold mt-1">Install WhatsFlow on iPhone or iPad</h3>
              </div>
              <button
                type="button"
                onClick={() => setShowIosGuide(false)}
                className="text-sm font-bold text-gray-400 cursor-pointer"
              >
                ✕
              </button>
            </div>
            <ol className="space-y-2.5 text-xs text-gray-700 dark:text-slate-300 bg-slate-50 dark:bg-slate-800/70 rounded-2xl p-4 border border-slate-200 dark:border-slate-700">
              <li><strong>1. Open in Safari:</strong> Visit <span className="font-mono">{publicOrigin}/downloads</span> in Safari and tap the <strong>Share [↑]</strong> button at the bottom.</li>
              <li><strong>2. Add to Home Screen:</strong> Scroll down and tap <strong>Add to Home Screen</strong>.</li>
              <li><strong>3. Confirm:</strong> Tap <strong>Add</strong> at the top-right. WhatsFlow opens full-screen right from your Home Screen.</li>
            </ol>
            <button
              type="button"
              onClick={() => setShowIosGuide(false)}
              className="w-full py-2.5 rounded-xl bg-slate-900 dark:bg-emerald-600 text-white text-xs font-extrabold cursor-pointer"
            >
              Got It
            </button>
          </div>
        </div>
      )}

      {/* Android Instant Fallback Guide */}
      {showAndroidGuide && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowAndroidGuide(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 space-y-4 shadow-2xl"
          >
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-base font-extrabold">Install on Android (2 Options)</h3>
              <button
                type="button"
                onClick={() => setShowAndroidGuide(false)}
                className="text-sm font-bold text-gray-400 cursor-pointer"
              >
                ✕
              </button>
            </div>
            <div className="space-y-3 text-xs text-gray-700 dark:text-slate-300">
              <p>
                <strong>Instant Browser App:</strong> In Chrome on Android, tap the <strong>⋮ Menu</strong> (top-right) and choose <strong>Add to Home screen → Install</strong>.
              </p>
              <p>
                <strong>Or Standalone APK ({apkSize}):</strong> Download <strong>WhatsFlow.apk</strong> below and tap Install.
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <a
                href={DEFAULT_APK_URL}
                download="WhatsFlow.apk"
                className="w-full py-2.5 rounded-xl bg-emerald-600 text-white text-xs font-extrabold text-center"
              >
                Download WhatsFlow.apk ({apkSize})
              </a>
              <button
                type="button"
                onClick={() => setShowAndroidGuide(false)}
                className="w-full py-2 text-xs font-bold text-gray-500 cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Desktop Instant Fallback Guide */}
      {showDesktopGuide && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowDesktopGuide(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-6 space-y-4 shadow-2xl"
          >
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-base font-extrabold">Install WhatsFlow on Desktop</h3>
              <button
                type="button"
                onClick={() => setShowDesktopGuide(false)}
                className="text-sm font-bold text-gray-400 cursor-pointer"
              >
                ✕
              </button>
            </div>
            <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">
              In Chrome or Microsoft Edge, click the <strong>Install App</strong> icon in the address bar (or open Browser Menu → <strong>Save and share / Apps → Install WhatsFlow AI</strong>), or download the Windows installer below.
            </p>
            <a
              href={DEFAULT_WINDOWS_URL}
              target="_blank"
              rel="noreferrer"
              className="block w-full py-2.5 rounded-xl bg-sky-600 text-white text-xs font-extrabold text-center"
            >
              Download Windows Installer (.EXE)
            </a>
          </div>
        </div>
      )}

      <PortalCopilot portalScope="downloads" pagePath="/downloads" />
    </div>
  );
}
