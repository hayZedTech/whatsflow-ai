"use client";

import { useEffect } from "react";
import { API_BASE, getOwnerToken } from "../lib/auth";

interface PortalCopilotProps {
  portalScope: "store" | "business" | "admin" | "downloads";
  activeTab?: string;
  selectedBusinessId?: number;
  selectedPartnerSlug?: string;
  pagePath?: string;
  platformWidgetKey?: string;
}

interface WidgetWindowGlobals {
  __wfWidgetLoaded?: boolean;
  __wfDestroyWidget?: () => void;
  __wfPendingPortalSession?: Record<string, unknown>;
  __wfSetPortalSession?: (sess: Record<string, unknown>) => void;
  __wfUpdateRoute?: (nextPath: string) => void;
}

export default function PortalCopilot({
  portalScope,
  activeTab = "",
  selectedBusinessId = 0,
  selectedPartnerSlug = "",
  pagePath = "/",
  platformWidgetKey = "",
}: PortalCopilotProps) {
  const token = typeof window !== "undefined" ? getOwnerToken() || "" : "";

  useEffect(() => {
    if (!token || typeof document === "undefined") return;

    const w = window as unknown as WidgetWindowGlobals;
    const prevLoginScript = document.getElementById("wf-login-widget-script");
    if (prevLoginScript) {
      prevLoginScript.remove();
      if (typeof w.__wfDestroyWidget === "function") {
        w.__wfDestroyWidget();
      }
    }

    const scriptId = "wf-portal-widget-script";
    if (!document.getElementById(scriptId) && !w.__wfWidgetLoaded) {
      const s = document.createElement("script");
      s.id = scriptId;
      s.src = `${API_BASE}/embed/widget.js`;
      s.async = true;
      s.setAttribute("data-api", API_BASE);
      s.setAttribute("data-platform", "true");
      if (platformWidgetKey.trim()) {
        s.setAttribute("data-key", platformWidgetKey.trim());
      }
      document.body.appendChild(s);
    }

    return () => {
      const mountedScript = document.getElementById(scriptId);
      if (mountedScript) mountedScript.remove();
      if (typeof w.__wfDestroyWidget === "function") {
        w.__wfDestroyWidget();
      }
    };
  }, [token, platformWidgetKey]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const w = window as unknown as WidgetWindowGlobals;
    const sessionObj = {
      token,
      portalScope,
      activeTab,
      selectedBusinessId,
      selectedPartnerSlug,
      pagePath,
    };
    w.__wfPendingPortalSession = sessionObj;
    if (typeof w.__wfSetPortalSession === "function") {
      w.__wfSetPortalSession(sessionObj);
    }
    if (typeof w.__wfUpdateRoute === "function" && pagePath) {
      w.__wfUpdateRoute(pagePath);
    }
  }, [token, portalScope, activeTab, selectedBusinessId, selectedPartnerSlug, pagePath]);

  return null;
}
