"use client";

import { useEffect } from "react";

export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

declare global {
  interface Window {
    __whatsflowDeferredPrompt?: BeforeInstallPromptEvent | null;
    __whatsflowHandleExternalUrl?: (url: string) => boolean;
    whatsflowDesktop?: {
      isDesktop?: boolean;
      platform?: string;
      openExternal?: (url: string) => Promise<void>;
      saveExportFile?: (filename: string, base64Data: string, mimeType: string) => Promise<{ ok?: boolean; canceled?: boolean }>;
    };
    Capacitor?: {
      isNativePlatform?: () => boolean;
      getPlatform?: () => string;
      Plugins?: {
        App?: {
          addListener?: (eventName: string, cb: (data?: { canGoBack?: boolean }) => void) => Promise<{ remove?: () => void }>;
          exitApp?: () => Promise<void>;
        };
        Browser?: {
          open?: (opts: { url: string }) => Promise<void>;
        };
      };
    };
  }
}

export default function PwaBridge() {
  useEffect(() => {
    if (typeof window === "undefined") return;

    const applySafeAreas = () => {
      try {
        const ua = window.navigator.userAgent || "";
        const isIOS =
          /iPhone|iPad|iPod/i.test(ua) ||
          (window.navigator.platform === "MacIntel" && window.navigator.maxTouchPoints > 1);
        const navStandalone = Boolean((window.navigator as unknown as { standalone?: boolean }).standalone);
        const isStandalone =
          navStandalone ||
          window.matchMedia?.("(display-mode: standalone)")?.matches ||
          window.matchMedia?.("(display-mode: fullscreen)")?.matches ||
          Boolean(window.Capacitor?.isNativePlatform?.());
        const screenMax = Math.max(window.screen?.width || 0, window.screen?.height || 0);
        const isPortrait = window.innerHeight >= window.innerWidth;
        let topPx = 0;
        let bottomPx = 0;
        if (isIOS && isStandalone) {
          if (isPortrait) {
            topPx = screenMax >= 812 ? 44 : 20;
            bottomPx = screenMax >= 812 ? 24 : 0;
          } else {
            bottomPx = screenMax >= 812 ? 20 : 0;
          }
        }
        document.documentElement.style.setProperty("--app-safe-top", `${topPx}px`);
        document.documentElement.style.setProperty("--app-safe-bottom", `${bottomPx}px`);
      } catch {
        // ignore safe area detection errors
      }
    };

    applySafeAreas();
    window.addEventListener("resize", applySafeAreas);
    window.addEventListener("orientationchange", applySafeAreas);

    const onBeforeInstallPrompt = (e: Event) => {
      e.preventDefault();
      window.__whatsflowDeferredPrompt = e as BeforeInstallPromptEvent;
      window.dispatchEvent(new Event("whatsflow-pwa-ready"));
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);

    // Service Worker for Instant PWA install (disabled inside Capacitor / Electron desktop shells)
    if ("serviceWorker" in navigator) {
      const isEmbeddedShell =
        Boolean(window.whatsflowDesktop?.isDesktop) ||
        Boolean(window.Capacitor?.isNativePlatform?.()) ||
        window.location.protocol === "file:";
      if (isEmbeddedShell) {
        navigator.serviceWorker
          .getRegistrations()
          .then((regs) => regs.forEach((r) => r.unregister().catch(() => {})))
          .catch(() => {});
      } else {
        navigator.serviceWorker.register("/sw.js").catch(() => {});
      }
    }

    // Native external link opener inside Capacitor / Electron (e.g. wa.me, mailto, checkout)
    const onDocClick = (e: MouseEvent) => {
      const isCap = Boolean(window.Capacitor?.isNativePlatform?.());
      const isDesk = Boolean(window.whatsflowDesktop?.isDesktop);
      if (!isCap && !isDesk) return;
      const target = e.target as HTMLElement | null;
      const anchor = target?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!anchor) return;
      const href = anchor.getAttribute("href") || "";
      if (!href) return;
      if (href.startsWith("https://wa.me/") || href.startsWith("mailto:") || href.startsWith("tel:")) {
        e.preventDefault();
        if (isDesk && window.whatsflowDesktop?.openExternal) {
          void window.whatsflowDesktop.openExternal(href);
        } else if (isCap && window.Capacitor?.Plugins?.Browser?.open) {
          void window.Capacitor.Plugins.Browser.open({ url: href });
        } else {
          window.open(href, "_blank", "noopener,noreferrer");
        }
      }
    };
    document.addEventListener("click", onDocClick);

    // Android hardware back button handling inside Capacitor
    let backSub: { remove?: () => void } | null = null;
    const isAndroidCap =
      Boolean(window.Capacitor?.isNativePlatform?.()) &&
      window.Capacitor?.getPlatform?.() === "android";
    if (isAndroidCap && window.Capacitor?.Plugins?.App?.addListener) {
      void window.Capacitor.Plugins.App.addListener("backButton", (data) => {
        if (data?.canGoBack || window.history.length > 1) {
          window.history.back();
        } else {
          void window.Capacitor?.Plugins?.App?.exitApp?.();
        }
      })
        .then((handle) => {
          backSub = handle;
        })
        .catch(() => {});
    }

    return () => {
      window.removeEventListener("resize", applySafeAreas);
      window.removeEventListener("orientationchange", applySafeAreas);
      window.removeEventListener("beforeinstallprompt", onBeforeInstallPrompt);
      document.removeEventListener("click", onDocClick);
      backSub?.remove?.();
    };
  }, []);

  return null;
}
