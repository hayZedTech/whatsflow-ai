"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import AccountSettingsModal from "../../components/AccountSettingsModal";
import {
  ButtonLoader,
  CardGridSkeleton,
  SectionSyncBadge,
  TableSectionSkeleton,
} from "../../components/Loaders";
import LockScreen from "../../components/LockScreen";
import Pagination from "../../components/Pagination";
import PasswordInput from "../../components/PasswordInput";
import PhoneInput from "../../components/PhoneInput";
import ResponsiveMobileCard from "../../components/ResponsiveMobileCard";
import UserProfileMenu from "../../components/UserProfileMenu";
import { API_BASE, AuthStatus, apiFetch, clearOwnerToken } from "../../lib/auth";

interface BusinessPortalPlatform {
  id: number;
  slug: string;
  name: string;
  api_base_url: string;
  tenants_sync_url: string;
  public_directory_url: string;
  platform_business_id: number | null;
  whatsapp_number: string;
  status: "active" | "pending_review" | "paused" | string;
  created_at: string | null;
  assistant_name: string;
  welcome_message: string;
  business_summary: string;
  escalation_phone: string | null;
  whatsapp_display_number: string;
  has_whatsapp_phone: boolean;
  webhook_url: string;
  has_webhook_secret: boolean;
  widget_key: string | null;
  total_stores: number;
  active_ai_stores: number;
  locked_stores: number;
}

interface BusinessStoreRow {
  id: number;
  name: string;
  store_code: string;
  external_store_id: string | null;
  plan_tier: string;
  ai_enabled: boolean;
  status: string;
  monthly_message_limit: number;
  owner_user_id: number | null;
  owner_email: string | null;
  owner_name: string | null;
  owner_phone: string;
  owner_email_verified: boolean;
  owner_account_status: string;
  directory_visible: boolean;
  industry: string;
  has_dedicated_phone: boolean;
  staff_count: number;
  messages_this_month: number;
  owner_store_count: number;
  created_at: string | null;
}

interface BusinessHelpRequest {
  id: number;
  business_id: number;
  business_name: string;
  store_code: string;
  requester_email: string;
  requester_name: string;
  topic: string;
  message: string;
  status: "open" | "in_progress" | "resolved";
  admin_notes: string;
  escalated_to_super_admin: boolean;
  escalated_at: string | null;
  created_at: string | null;
}

export default function BusinessOwnerPortalPage() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);

  const [businesses, setBusinesses] = useState<BusinessPortalPlatform[]>([]);
  const [selectedSlug, setSelectedSlug] = useState<string>("");
  const [stores, setStores] = useState<BusinessStoreRow[]>([]);
  const [helpRequests, setHelpRequests] = useState<BusinessHelpRequest[]>([]);

  const [activeTab, setActiveTab] = useState<"stores" | "config" | "support">("stores");
  const [loadingBusinesses, setLoadingBusinesses] = useState(false);
  const [loadingStores, setLoadingStores] = useState(false);
  const [loadingHelp, setLoadingHelp] = useState(false);

  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  // Store filters & pagination
  const [storeSearch, setStoreSearch] = useState("");
  const [storeFilter, setStoreFilter] = useState<"all" | "active" | "locked" | "paused">("all");
  const [storePage, setStorePage] = useState(1);
  const [storePageSize, setStorePageSize] = useState(10);

  // Action dropdown menu
  const [openStoreMenu, setOpenStoreMenu] = useState<{
    store: BusinessStoreRow;
    top: number;
    right: number;
  } | null>(null);
  const [busyStoreId, setBusyStoreId] = useState<number | null>(null);
  const [syncingStores, setSyncingStores] = useState(false);

  // Edit Store Owner modal
  const [editingOwner, setEditingOwner] = useState<{
    userId: number;
    storeName: string;
    fullName: string;
    email: string;
    phone: string;
  } | null>(null);
  const [savingOwnerEdit, setSavingOwnerEdit] = useState(false);

  // Business config form
  const [cfgName, setCfgName] = useState("");
  const [cfgAssistantName, setCfgAssistantName] = useState("Lina");
  const [cfgWelcome, setCfgWelcome] = useState("");
  const [cfgSummary, setCfgSummary] = useState("");
  const [cfgEscalations, setCfgEscalations] = useState<string[]>([""]);
  const [cfgDisplayNumber, setCfgDisplayNumber] = useState("");
  const [cfgPhoneId, setCfgPhoneId] = useState("");
  const [cfgApiBase, setCfgApiBase] = useState("");
  const [cfgTenantsUrl, setCfgTenantsUrl] = useState("");
  const [cfgDirUrl, setCfgDirUrl] = useState("");
  const [cfgWebhookUrl, setCfgWebhookUrl] = useState("");
  const [cfgWebhookSecret, setCfgWebhookSecret] = useState("");
  const [savingConfig, setSavingConfig] = useState(false);
  const [togglingWidget, setTogglingWidget] = useState(false);

  // Register new Business modal
  const [showRegisterModal, setShowRegisterModal] = useState(false);
  const [newBizName, setNewBizName] = useState("");
  const [newBizSlug, setNewBizSlug] = useState("");
  const [newBizAssistant, setNewBizAssistant] = useState("Lina");
  const [newBizApiBase, setNewBizApiBase] = useState("");
  const [newBizTenantsUrl, setNewBizTenantsUrl] = useState("");
  const [newBizWaNumber, setNewBizWaNumber] = useState("");
  const [registeringBiz, setRegisteringBiz] = useState(false);
  const [revealedSecretCreds, setRevealedSecretCreds] = useState<{
    slug: string;
    name: string;
    sync_secret: string;
    endpoints?: Record<string, string>;
  } | null>(null);

  // Direct Super Admin escalation modal
  const [showEscalateModal, setShowEscalateModal] = useState(false);
  const [escTopic, setEscTopic] = useState("api_and_sync");
  const [escMessage, setEscMessage] = useState("");
  const [sendingEscalation, setSendingEscalation] = useState(false);

  // Confirm modal
  const [confirmState, setConfirmState] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    tone: "emerald" | "indigo" | "amber" | "rose";
    withNotes?: boolean;
    notesPlaceholder?: string;
    onConfirm: (notes: string) => Promise<void> | void;
  } | null>(null);
  const [confirmNotes, setConfirmNotes] = useState("");
  const [confirmBusy, setConfirmBusy] = useState(false);

  // Account & dark mode
  const [showAccountModal, setShowAccountModal] = useState(false);
  const [darkMode, setDarkMode] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const saved = window.localStorage.getItem("whatsflow_theme");
    const isDark = saved === "dark";
    setDarkMode(isDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, []);

  function toggleTheme() {
    const next = !darkMode;
    setDarkMode(next);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("whatsflow_theme", next ? "dark" : "light");
      document.documentElement.classList.toggle("dark", next);
    }
  }

  const activeBiz = useMemo(
    () => businesses.find((b) => b.slug === selectedSlug) || businesses[0] || null,
    [businesses, selectedSlug]
  );

  const populateConfigForm = useCallback((biz: BusinessPortalPlatform | null) => {
    if (!biz) return;
    setCfgName(biz.name || "");
    setCfgAssistantName(biz.assistant_name || "Lina");
    setCfgWelcome(biz.welcome_message || "");
    setCfgSummary(biz.business_summary || "");
    const parts = (biz.escalation_phone || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    setCfgEscalations(parts.length ? parts : [""]);
    setCfgDisplayNumber(biz.whatsapp_display_number || biz.whatsapp_number || "");
    setCfgPhoneId("");
    setCfgApiBase(biz.api_base_url || "");
    setCfgTenantsUrl(biz.tenants_sync_url || "");
    setCfgDirUrl(biz.public_directory_url || "");
    setCfgWebhookUrl(biz.webhook_url || "");
    setCfgWebhookSecret("");
  }, []);

  const loadBizChildren = useCallback(async (slug: string) => {
    if (!slug) {
      setStores([]);
      setHelpRequests([]);
      return;
    }
    setLoadingStores(true);
    setLoadingHelp(true);
    try {
      const [sRes, hRes] = await Promise.all([
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/stores`),
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/help-requests`),
      ]);
      if (sRes.ok) setStores(await sRes.json());
      if (hRes.ok) setHelpRequests(await hRes.json());
    } finally {
      setLoadingStores(false);
      setLoadingHelp(false);
    }
  }, []);

  const loadPortalData = useCallback(
    async (preferredSlug?: string) => {
      setErrorMsg("");
      setLoadingBusinesses(true);
      try {
        const stRes = await apiFetch("/api/v1/auth/status");
        const stData: AuthStatus = await stRes.json();
        setAuthStatus(stData);
        if (!stData.authenticated) {
          setAuthenticated(false);
          return;
        }
        setAuthenticated(true);
        const res = await apiFetch("/api/v1/business-portal/businesses");
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || "Could not load Business Owner portal.");
        }
        const list: BusinessPortalPlatform[] = await res.json();
        setBusinesses(list);
        const nextSlug =
          preferredSlug && list.some((b) => b.slug === preferredSlug)
            ? preferredSlug
            : selectedSlug && list.some((b) => b.slug === selectedSlug)
            ? selectedSlug
            : list[0]?.slug || "";
        setSelectedSlug(nextSlug);
        const chosen = list.find((b) => b.slug === nextSlug) || list[0] || null;
        populateConfigForm(chosen);
        if (nextSlug) await loadBizChildren(nextSlug);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Failed loading Business Owner Console.");
      } finally {
        setLoadingBusinesses(false);
        setAuthChecked(true);
      }
    },
    [loadBizChildren, populateConfigForm, selectedSlug]
  );

  useEffect(() => {
    void loadPortalData();
  }, [loadPortalData]);

  useEffect(() => {
    if (!openStoreMenu) return;
    const close = () => setOpenStoreMenu(null);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [openStoreMenu]);

  async function handleSelectBusiness(nextSlug: string) {
    setSelectedSlug(nextSlug);
    setStorePage(1);
    setOpenStoreMenu(null);
    const chosen = businesses.find((b) => b.slug === nextSlug) || null;
    populateConfigForm(chosen);
    await loadBizChildren(nextSlug);
  }

  async function handleRegisterBusiness(e: React.FormEvent) {
    e.preventDefault();
    if (!newBizName.trim() || registeringBiz) return;
    setRegisteringBiz(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/business-portal/businesses", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: newBizName.trim(),
          slug: newBizSlug.trim() || undefined,
          assistant_name: newBizAssistant.trim() || "Lina",
          api_base_url: newBizApiBase.trim() || undefined,
          tenants_sync_url: newBizTenantsUrl.trim() || undefined,
          whatsapp_number: newBizWaNumber.trim() || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not register Business.");
      setShowRegisterModal(false);
      setNewBizName("");
      setNewBizSlug("");
      setNewBizAssistant("Lina");
      setNewBizApiBase("");
      setNewBizTenantsUrl("");
      setNewBizWaNumber("");
      setRevealedSecretCreds({
        slug: data.slug,
        name: data.name,
        sync_secret: data.sync_secret,
        endpoints: data.endpoints,
      });
      setNotice(
        data.status === "pending_review"
          ? `Business "${data.name}" submitted! Save your API secret below while Super Admin approves it.`
          : `Business "${data.name}" created and active.`
      );
      await loadPortalData(data.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed registering Business.");
    } finally {
      setRegisteringBiz(false);
    }
  }

  async function handleSaveBusinessConfig(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || savingConfig) return;
    setSavingConfig(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: cfgName.trim() || activeBiz.name,
            assistant_name: cfgAssistantName.trim() || "Lina",
            welcome_message: cfgWelcome.trim(),
            business_summary: cfgSummary.trim(),
            escalation_phone: cfgEscalations.map((s) => s.trim()).filter(Boolean).slice(0, 5).join(", "),
            whatsapp_display_number: cfgDisplayNumber.trim(),
            whatsapp_phone_id: cfgPhoneId.trim() || undefined,
            api_base_url: cfgApiBase.trim(),
            tenants_sync_url: cfgTenantsUrl.trim(),
            public_directory_url: cfgDirUrl.trim(),
            webhook_url: cfgWebhookUrl.trim(),
            webhook_secret: cfgWebhookSecret.trim() || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating Business settings.");
      setCfgPhoneId("");
      setCfgWebhookSecret("");
      setNotice(
        `Saved ${data.name}. Unified AI Name "${cfgAssistantName.trim() || "Lina"}" now applies across all ${data.name} stores.`
      );
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSavingConfig(false);
    }
  }

  async function handleToggleBusinessWidget() {
    if (!activeBiz || togglingWidget) return;
    setTogglingWidget(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enable_public_widget: !activeBiz.widget_key }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not update website widget.");
      setNotice(activeBiz.widget_key ? "Website Chatbox Widget disabled." : "Website Chatbox Widget enabled.");
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Widget update failed.");
    } finally {
      setTogglingWidget(false);
    }
  }

  async function handleSyncStoresNow() {
    if (!activeBiz || syncingStores) return;
    setSyncingStores(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/sync`,
        { method: "POST" }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Store sync failed.");
      setNotice(`Synced ${data.synced || 0} store(s) from ${activeBiz.name}.`);
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Store sync failed.");
    } finally {
      setSyncingStores(false);
    }
  }

  async function handleToggleStoreAi(store: BusinessStoreRow) {
    if (!activeBiz) return;
    setBusyStoreId(store.id);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/stores/${store.id}/toggle-ai`,
        { method: "PATCH" }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not update store status.");
      setNotice(`Store "${store.name}" is now ${data.status}.`);
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusyStoreId(null);
    }
  }

  async function handleSendOwnerReset(store: BusinessStoreRow) {
    if (!activeBiz || !store.owner_user_id) return;
    setBusyStoreId(store.id);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/owners/${store.owner_user_id}/send-reset`,
        { method: "POST" }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not send password reset.");
      setNotice(`Password reset email dispatched to ${data.email}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Password reset failed.");
    } finally {
      setBusyStoreId(null);
    }
  }

  async function handleSaveOwnerEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !editingOwner || savingOwnerEdit) return;
    setSavingOwnerEdit(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/owners/${editingOwner.userId}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            full_name: editingOwner.fullName.trim(),
            email: editingOwner.email.trim(),
            phone: editingOwner.phone.trim(),
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating store owner.");
      setNotice(`Updated owner details for ${data.full_name || data.email}.`);
      setEditingOwner(null);
      await loadBizChildren(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed.");
    } finally {
      setSavingOwnerEdit(false);
    }
  }

  async function handleDirectEscalate(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || escMessage.trim().length < 5 || sendingEscalation) return;
    setSendingEscalation(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/escalate`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ topic: escTopic, message: escMessage.trim() }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not send escalation.");
      setShowEscalateModal(false);
      setEscMessage("");
      setNotice("Critical technical issue escalated to Super Admin / Developer.");
      await loadBizChildren(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Escalation failed.");
    } finally {
      setSendingEscalation(false);
    }
  }

  function copyUpgradeReminder(store: BusinessStoreRow) {
    if (!activeBiz) return;
    const msg = `Hello ${store.owner_name || "Partner"}, WhatsFlow AI (powered by ${activeBiz.assistant_name || "Lina"}) is ready for your store "${store.name}" (#${store.store_code}). Upgrade your plan on ${activeBiz.name} anytime to unlock 24/7 automated WhatsApp sales, live stock lookups, and order capture!`;
    void navigator.clipboard?.writeText(msg);
    setNotice(`Copied upgrade invitation message for ${store.name}.`);
  }

  const filteredStores = useMemo(() => {
    const q = storeSearch.trim().toLowerCase();
    return stores.filter((s) => {
      if (storeFilter === "active" && !(s.status === "active" && s.ai_enabled)) return false;
      if (storeFilter === "locked" && s.ai_enabled) return false;
      if (storeFilter === "paused" && s.status !== "suspended") return false;
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        (s.store_code || "").toLowerCase().includes(q) ||
        (s.owner_name || "").toLowerCase().includes(q) ||
        (s.owner_email || "").toLowerCase().includes(q)
      );
    });
  }, [stores, storeSearch, storeFilter]);

  const pagedStores = useMemo(() => {
    const start = (storePage - 1) * storePageSize;
    return filteredStores.slice(start, start + storePageSize);
  }, [filteredStores, storePage, storePageSize]);

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-slate-50 dark:bg-slate-950 p-6 flex flex-col justify-center max-w-5xl mx-auto">
        <div className="space-y-4">
          <div className="flex items-center gap-2 text-xs font-extrabold text-sky-700 dark:text-sky-300">
            <span className="inline-block w-2.5 h-2.5 rounded-full bg-sky-500 animate-pulse" />
            <span>Loading Business Owner Console...</span>
          </div>
          <CardGridSkeleton count={3} label="Loading your Businesses and Stores..." />
        </div>
      </div>
    );
  }

  if (!authenticated) {
    return (
      <LockScreen
        onUnlocked={async () => {
          await loadPortalData();
        }}
        authStatus={authStatus}
      />
    );
  }

  const hasStoreAccess = (authStatus?.user?.active_ai_store_count || 0) > 0;

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-gray-900 dark:text-slate-100">
      {/* HEADER */}
      <header className="sticky top-0 z-30 bg-white/95 dark:bg-slate-900/95 backdrop-blur border-b border-gray-200 dark:border-slate-800 px-4 sm:px-6 py-3">
        <div className="max-w-6xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-sky-600 to-indigo-700 text-white font-black flex items-center justify-center shadow-sm shrink-0">
              B
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="font-extrabold text-sm sm:text-base truncate">
                  Business Owner Console
                </h1>
                {activeBiz && (
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                      activeBiz.status === "active"
                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                        : "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                    }`}
                  >
                    {activeBiz.status === "pending_review" ? "Pending Admin Approval" : activeBiz.status}
                  </span>
                )}
              </div>
              <p className="text-[11px] text-gray-500 dark:text-slate-400 truncate">
                Manage your Businesses, Unified AI Name, APIs &amp; Store Owners
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {businesses.length > 0 && (
              <select
                value={activeBiz?.slug || ""}
                onChange={(e) => {
                  const next = e.target.value;
                  if (!next || next === activeBiz?.slug) return;
                  const target = businesses.find((b) => b.slug === next);
                  setConfirmNotes("");
                  setConfirmState({
                    title: "Switch Business?",
                    message: `Switch from "${activeBiz?.name}" to "${target?.name || next}"?`,
                    confirmLabel: "Switch Business",
                    tone: "indigo",
                    onConfirm: async () => handleSelectBusiness(next),
                  });
                }}
                className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-bold"
              >
                {businesses.map((b) => (
                  <option key={b.slug} value={b.slug}>
                    {b.name} ({b.total_stores} stores)
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              onClick={() => setShowRegisterModal(true)}
              className="px-3 py-1.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer"
            >
              + Register Business
            </button>

            {authStatus?.is_super_admin && (
              <button
                type="button"
                onClick={() => {
                  setConfirmNotes("");
                  setConfirmState({
                    title: "Switch to Super Admin Console?",
                    message: "Leave Business Owner Console and open the Platform Super Admin Console?",
                    confirmLabel: "Open Super Admin",
                    tone: "indigo",
                    onConfirm: async () => {
                      window.location.href = "/admin";
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/60 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-xs font-bold cursor-pointer"
              >
                Super Admin
              </button>
            )}

            {hasStoreAccess && (
              <button
                type="button"
                onClick={() => {
                  setConfirmNotes("");
                  setConfirmState({
                    title: "Switch to Store Workspace?",
                    message: "Switch from Business Owner Console to your personal Store Owner Workspace?",
                    confirmLabel: "Open Store Workspace",
                    tone: "emerald",
                    onConfirm: async () => {
                      window.location.href = "/";
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
              >
                My Store Workspace
              </button>
            )}

            <button
              type="button"
              onClick={toggleTheme}
              title="Toggle theme"
              className="p-2 rounded-xl bg-gray-100 dark:bg-slate-800 border border-gray-200 dark:border-slate-700 text-xs font-bold cursor-pointer"
            >
              {darkMode ? "Light" : "Dark"}
            </button>

            <UserProfileMenu
              fullName={authStatus?.user?.full_name}
              email={authStatus?.user?.email}
              role={authStatus?.user?.role || "business_owner"}
              avatarUrl={authStatus?.user?.avatar_url}
              isSuperAdmin={Boolean(authStatus?.is_super_admin)}
              isBusinessOwner={true}
              onOpenAccount={() => setShowAccountModal(true)}
              onSwitchToAdmin={
                authStatus?.is_super_admin
                  ? () => {
                      setConfirmNotes("");
                      setConfirmState({
                        title: "Switch to Super Admin Console?",
                        message: "Open Platform Super Admin Console?",
                        confirmLabel: "Open Admin",
                        tone: "indigo",
                        onConfirm: async () => {
                          window.location.href = "/admin";
                        },
                      });
                    }
                  : undefined
              }
              onSwitchToOwner={
                hasStoreAccess
                  ? () => {
                      setConfirmNotes("");
                      setConfirmState({
                        title: "Switch to Store Workspace?",
                        message: "Leave Business Owner Console and open your Store Workspace?",
                        confirmLabel: "Open Store Workspace",
                        tone: "emerald",
                        onConfirm: async () => {
                          window.location.href = "/";
                        },
                      });
                    }
                  : undefined
              }
              switchToOwnerLabel="Switch to Store Workspace"
              onSignOut={() => {
                setConfirmNotes("");
                setConfirmState({
                  title: "Sign Out of WhatsFlow AI?",
                  message: "Are you sure you want to sign out?",
                  confirmLabel: "Yes, Sign Out",
                  tone: "rose",
                  onConfirm: async () => {
                    clearOwnerToken();
                    if (typeof window !== "undefined") window.location.replace("/");
                  },
                });
              }}
            />
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto p-4 sm:p-6 space-y-5">
        {notice && (
          <div className="rounded-xl bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-500/40 px-4 py-2.5 text-xs font-semibold text-emerald-800 dark:text-emerald-200">
            {notice}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-500/40 px-4 py-2.5 text-xs font-semibold text-rose-800 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        {revealedSecretCreds && (
          <div className="rounded-2xl border border-emerald-300 dark:border-emerald-500/40 bg-emerald-50 dark:bg-emerald-950/40 p-4 space-y-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <strong className="text-emerald-900 dark:text-emerald-100">
                API Integration Secret for {revealedSecretCreds.name} ({revealedSecretCreds.slug})
              </strong>
              <button
                type="button"
                onClick={() => setRevealedSecretCreds(null)}
                className="font-bold text-emerald-700 dark:text-emerald-300 cursor-pointer"
              >
                Dismiss
              </button>
            </div>
            <div className="bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/30 rounded-xl p-3 font-mono text-[11px] space-y-1 overflow-x-auto">
              <div>PARTNER_SLUG={revealedSecretCreds.slug}</div>
              <div>PARTNER_SECRET={revealedSecretCreds.sync_secret}</div>
              <div>SYNC_ENDPOINT=/api/v1/partners/{revealedSecretCreds.slug}/sync</div>
              <div>SSO_ENDPOINT=/api/v1/partners/{revealedSecretCreds.slug}/sso</div>
              <div>WIDGET_CONFIG=/api/v1/partners/{revealedSecretCreds.slug}/widget/config</div>
            </div>
          </div>
        )}

        {loadingBusinesses && businesses.length === 0 ? (
          <CardGridSkeleton count={3} label="Loading your Businesses..." />
        ) : !activeBiz ? (
          <div className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-800 p-8 text-center space-y-4">
            <h2 className="text-lg font-extrabold">Register Your First Business on WhatsFlow</h2>
            <p className="text-xs text-gray-500 dark:text-slate-400 max-w-md mx-auto">
              A Business represents your SaaS app or platform (like Qidvent or Kidaf). Once registered and approved by Super Admin, you can connect your APIs, set one unified AI Name, and sync all your store owners automatically.
            </p>
            <button
              type="button"
              onClick={() => setShowRegisterModal(true)}
              className="px-5 py-2.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer"
            >
              + Register Business Now
            </button>
          </div>
        ) : (
          <>
            {/* 4-Step Setup Checklist Strip */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 sm:p-4 grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
              {[
                {
                  step: "1. Business Approved",
                  done: activeBiz.status === "active",
                  sub: activeBiz.status === "active" ? "Approved & Active" : "Waiting Super Admin",
                },
                {
                  step: "2. Unified AI Name",
                  done: Boolean(activeBiz.assistant_name),
                  sub: `Active: ${activeBiz.assistant_name || "Lina"}`,
                },
                {
                  step: "3. Sync API Connected",
                  done: Boolean(activeBiz.tenants_sync_url || activeBiz.api_base_url),
                  sub: activeBiz.tenants_sync_url || activeBiz.api_base_url ? "Configured" : "Add Sync URL",
                },
                {
                  step: "4. Synced Stores",
                  done: activeBiz.total_stores > 0,
                  sub: `${activeBiz.active_ai_stores} Active / ${activeBiz.locked_stores} Plan Locked`,
                },
              ].map((item) => (
                <div
                  key={item.step}
                  className={`rounded-xl border px-3 py-2 ${
                    item.done
                      ? "bg-emerald-50/70 dark:bg-emerald-950/30 border-emerald-200 dark:border-emerald-500/30"
                      : "bg-amber-50/70 dark:bg-amber-950/20 border-amber-200 dark:border-amber-500/30"
                  }`}
                >
                  <div className="font-extrabold flex items-center gap-1.5">
                    <span
                      className={`inline-block w-2 h-2 rounded-full ${
                        item.done ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    <span className="truncate">{item.step}</span>
                  </div>
                  <div className="text-[11px] text-gray-600 dark:text-slate-300 mt-0.5 truncate">
                    {item.sub}
                  </div>
                </div>
              ))}
            </div>

            {/* Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-2">
                {[
                  { id: "stores" as const, label: `Stores & Owners (${stores.length})`, badge: activeBiz.locked_stores },
                  { id: "config" as const, label: "Unified AI & Business APIs", badge: 0 },
                  {
                    id: "support" as const,
                    label: `Support & Escalations (${helpRequests.length})`,
                    badge: helpRequests.filter((h) => h.status === "open").length,
                  },
                ].map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setActiveTab(t.id)}
                    className={`px-4 py-2 rounded-xl text-xs font-extrabold cursor-pointer transition inline-flex items-center gap-2 ${
                      activeTab === t.id
                        ? "bg-sky-600 text-white shadow-sm"
                        : "bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-800 text-gray-700 dark:text-slate-200"
                    }`}
                  >
                    <span>{t.label}</span>
                    {t.badge > 0 && (
                      <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-amber-300 text-amber-950">
                        {t.badge}
                      </span>
                    )}
                  </button>
                ))}
              </div>

              {(activeBiz.tenants_sync_url || activeBiz.api_base_url) && activeBiz.status === "active" && (
                <button
                  type="button"
                  disabled={syncingStores}
                  onClick={() => void handleSyncStoresNow()}
                  className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                >
                  <ButtonLoader
                    busy={syncingStores}
                    busyText={`Syncing ${activeBiz.name}...`}
                    idleText={`Sync Stores from ${activeBiz.name}`}
                  />
                </button>
              )}
            </div>

            {/* TAB 1: STORES & OWNERS */}
            {activeTab === "stores" && (
              <div className="space-y-3">
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 flex flex-wrap items-center justify-between gap-2.5">
                  <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[220px]">
                    <input
                      value={storeSearch}
                      onChange={(e) => {
                        setStoreSearch(e.target.value);
                        setStorePage(1);
                      }}
                      placeholder="Search store name, #code, owner name, email..."
                      className="flex-1 min-w-[200px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                    />
                    <select
                      value={storeFilter}
                      onChange={(e) => {
                        setStoreFilter(e.target.value as typeof storeFilter);
                        setStorePage(1);
                      }}
                      className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-bold"
                    >
                      <option value="all">All Stores ({stores.length})</option>
                      <option value="active">
                        AI Active ({stores.filter((s) => s.status === "active" && s.ai_enabled).length})
                      </option>
                      <option value="locked">
                        Plan Locked / Upgrade Needed ({stores.filter((s) => !s.ai_enabled).length})
                      </option>
                      <option value="paused">
                        Paused ({stores.filter((s) => s.status === "suspended").length})
                      </option>
                    </select>
                  </div>
                  <SectionSyncBadge busy={loadingStores && stores.length > 0} label="Refreshing stores..." />
                </div>

                {loadingStores && stores.length === 0 ? (
                  <TableSectionSkeleton rows={5} cols={6} label="Loading synced stores..." />
                ) : filteredStores.length === 0 ? (
                  <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-8 text-center text-xs text-gray-500">
                    No synced stores match this filter yet.
                  </div>
                ) : (
                  <>
                    {/* Mobile 3-Tier Cards */}
                    <div className="md:hidden space-y-3">
                      {pagedStores.map((s) => {
                        const badge = !s.ai_enabled
                          ? { label: `Plan Locked (${s.plan_tier})`, variant: "amber" as const }
                          : s.status === "suspended"
                          ? { label: "Paused", variant: "red" as const }
                          : { label: "AI Active", variant: "emerald" as const };
                        return (
                          <ResponsiveMobileCard
                            key={s.id}
                            title={s.name}
                            subtitle={`#${s.store_code} | ${s.industry}`}
                            badge={badge}
                            rows={[
                              {
                                label: "Store Owner",
                                value: `${s.owner_name || "Unknown"}${s.owner_store_count > 1 ? ` (${s.owner_store_count} stores)` : ""}`,
                              },
                              { label: "Owner Email", value: s.owner_email || "Not linked" },
                              { label: "Plan & Usage", value: `${s.plan_tier} | ${s.messages_this_month} msgs` },
                            ]}
                            extraActions={[
                              ...(!s.ai_enabled
                                ? [
                                    {
                                      label: "Copy Upgrade Invite",
                                      variant: "warning" as const,
                                      onClick: () => copyUpgradeReminder(s),
                                    },
                                  ]
                                : []),
                              ...(s.owner_user_id
                                ? [
                                    {
                                      label: "Edit Owner",
                                      variant: "secondary" as const,
                                      onClick: () =>
                                        setEditingOwner({
                                          userId: s.owner_user_id!,
                                          storeName: s.name,
                                          fullName: s.owner_name || "",
                                          email: s.owner_email || "",
                                          phone: s.owner_phone || "",
                                        }),
                                    },
                                    {
                                      label: "Reset Password",
                                      variant: "secondary" as const,
                                      onClick: () => {
                                        setConfirmNotes("");
                                        setConfirmState({
                                          title: "Send Password Reset Email?",
                                          message: `Send a password reset link to ${s.owner_email} for ${s.name}?`,
                                          confirmLabel: "Send Reset Link",
                                          tone: "indigo",
                                          onConfirm: async () => handleSendOwnerReset(s),
                                        });
                                      },
                                    },
                                  ]
                                : []),
                            ]}
                          />
                        );
                      })}
                    </div>

                    {/* Desktop Table */}
                    <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
                      <div className="overflow-x-auto">
                        <table className="w-full text-left border-collapse text-xs">
                          <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300 border-b border-gray-200 dark:border-slate-800">
                            <tr>
                              <th className="p-3">Store &amp; #Code (Read-Only)</th>
                              <th className="p-3">Store Owner</th>
                              <th className="p-3">App Plan</th>
                              <th className="p-3">AI Eligibility</th>
                              <th className="p-3">Usage (Mo)</th>
                              <th className="p-3 text-right">Actions</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                            {pagedStores.map((s) => {
                              const isActive = s.status === "active" && s.ai_enabled;
                              return (
                                <tr key={s.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                                  <td className="p-3">
                                    <div className="font-extrabold text-gray-900 dark:text-white">{s.name}</div>
                                    <div className="text-[11px] font-mono text-gray-500 dark:text-slate-400">
                                      #{s.store_code} | {s.directory_visible ? "Public" : "Private"}
                                    </div>
                                  </td>
                                  <td className="p-3">
                                    <div className="font-bold">
                                      {s.owner_name || "Unassigned"}
                                      {s.owner_store_count > 1 && (
                                        <span className="ml-1.5 px-1.5 py-0.5 rounded-full text-[10px] bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-200">
                                          {s.owner_store_count} stores
                                        </span>
                                      )}
                                    </div>
                                    <div className="text-[11px] text-gray-500 dark:text-slate-400">
                                      {s.owner_email || "No email"}
                                    </div>
                                  </td>
                                  <td className="p-3 uppercase font-bold text-[11px]">{s.plan_tier}</td>
                                  <td className="p-3">
                                    {!s.ai_enabled ? (
                                      <span className="inline-flex px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200">
                                        Plan Locked (Upgrade on {activeBiz.name})
                                      </span>
                                    ) : isActive ? (
                                      <span className="inline-flex px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                                        AI Active
                                      </span>
                                    ) : (
                                      <span className="inline-flex px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200">
                                        Paused
                                      </span>
                                    )}
                                  </td>
                                  <td className="p-3">
                                    <div>{s.messages_this_month} msgs</div>
                                    <div className="text-[11px] text-gray-400">{s.staff_count} staff</div>
                                  </td>
                                  <td className="p-3 text-right">
                                    <button
                                      type="button"
                                      disabled={busyStoreId === s.id}
                                      onClick={(e) => {
                                        const rect = e.currentTarget.getBoundingClientRect();
                                        setOpenStoreMenu((prev) =>
                                          prev?.store.id === s.id
                                            ? null
                                            : {
                                                store: s,
                                                top: Math.min(rect.bottom + 6, window.innerHeight - 230),
                                                right: Math.max(window.innerWidth - rect.right, 12),
                                              }
                                        );
                                      }}
                                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 font-bold text-xs cursor-pointer"
                                    >
                                      <span>{busyStoreId === s.id ? "Working..." : "Actions"}</span>
                                      <span>&#9662;</span>
                                    </button>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                      <Pagination
                        currentPage={storePage}
                        totalItems={filteredStores.length}
                        pageSize={storePageSize}
                        onPageChange={setStorePage}
                        onPageSizeChange={setStorePageSize}
                        itemName="stores"
                      />
                    </div>
                  </>
                )}
              </div>
            )}

            {/* TAB 2: UNIFIED AI & BUSINESS APIS */}
            {activeTab === "config" && (
              <form
                onSubmit={handleSaveBusinessConfig}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4"
              >
                <div>
                  <h2 className="text-sm font-extrabold">
                    {activeBiz.name} Unified AI Identity &amp; Developer Connectors
                  </h2>
                  <p className="text-xs text-gray-500 dark:text-slate-400">
                    The AI Name and Business APIs configured here automatically apply across every synced store under {activeBiz.name}. Store Owners cannot override your Business AI Name or API endpoints.
                  </p>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold mb-1">Business Name</label>
                    <input
                      value={cfgName}
                      onChange={(e) => setCfgName(e.target.value)}
                      required
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Unified AI Assistant Name (Used by ALL {activeBiz.name} Stores)
                    </label>
                    <input
                      value={cfgAssistantName}
                      onChange={(e) => setCfgAssistantName(e.target.value)}
                      placeholder="Lina"
                      className="w-full bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-300 dark:border-emerald-500/40 rounded-xl px-3 py-2 text-xs font-bold"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-[11px] font-bold mb-1">Business Welcome Greeting</label>
                  <input
                    value={cfgWelcome}
                    onChange={(e) => setCfgWelcome(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-bold mb-1">
                    Business Overview, Plans &amp; Onboarding Context
                  </label>
                  <textarea
                    rows={4}
                    value={cfgSummary}
                    onChange={(e) => setCfgSummary(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Partner Base API URL
                    </label>
                    <input
                      value={cfgApiBase}
                      onChange={(e) => setCfgApiBase(e.target.value)}
                      placeholder="https://qidvent.com"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Store Sync Pull URL
                    </label>
                    <input
                      value={cfgTenantsUrl}
                      onChange={(e) => setCfgTenantsUrl(e.target.value)}
                      placeholder="https://.../internal-tenants"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Public Directory URL (Optional)
                    </label>
                    <input
                      value={cfgDirUrl}
                      onChange={(e) => setCfgDirUrl(e.target.value)}
                      placeholder="https://.../public-directory"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Meta WhatsApp Phone Number ID ({activeBiz.has_whatsapp_phone ? "Connected" : "Optional"})
                    </label>
                    <input
                      value={cfgPhoneId}
                      onChange={(e) => setCfgPhoneId(e.target.value)}
                      placeholder="Leave blank to keep existing"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold mb-1">
                      Shared AI WhatsApp Display Number
                    </label>
                    <PhoneInput
                      value={cfgDisplayNumber}
                      onChange={(val) => setCfgDisplayNumber(val)}
                      placeholder="8012345678"
                      inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                      selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
                    />
                  </div>
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-[11px] font-bold">
                      Business Escalation Phones ({cfgEscalations.length}/5 max)
                    </label>
                    {cfgEscalations.length < 5 && (
                      <button
                        type="button"
                        onClick={() => setCfgEscalations((p) => (p.length >= 5 ? p : [...p, ""]))}
                        className="text-[11px] font-bold text-sky-600 cursor-pointer"
                      >
                        + Add Number
                      </button>
                    )}
                  </div>
                  <div className="grid sm:grid-cols-2 gap-2">
                    {cfgEscalations.map((num, idx) => (
                      <div key={idx} className="flex items-center gap-1.5">
                        <PhoneInput
                          wrapperClassName="flex-1"
                          value={num}
                          onChange={(val) =>
                            setCfgEscalations((p) => p.map((v, i) => (i === idx ? val : v)))
                          }
                          placeholder="8012345678"
                          inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                          selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-1.5 text-xs font-semibold shrink-0"
                        />
                        {cfgEscalations.length > 1 && (
                          <button
                            type="button"
                            onClick={() =>
                              setCfgEscalations((p) => p.filter((_, i) => i !== idx))
                            }
                            className="px-2 py-1.5 rounded-xl border border-rose-300/40 text-rose-500 text-xs font-bold cursor-pointer"
                          >
                            &times;
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-gray-100 dark:border-slate-800">
                  <div>
                    <label className="block text-[11px] font-bold mb-1">Outbound Actions Webhook URL</label>
                    <input
                      type="url"
                      value={cfgWebhookUrl}
                      onChange={(e) => setCfgWebhookUrl(e.target.value)}
                      placeholder="https://api.yourapp.com/webhooks/whatsflow"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold mb-1">Webhook Signing Secret</label>
                    <PasswordInput
                      value={cfgWebhookSecret}
                      onChange={(e) => setCfgWebhookSecret(e.target.value)}
                      autoComplete="new-password"
                      placeholder={activeBiz.has_webhook_secret ? "Saved (leave blank to keep)" : "Optional HMAC secret"}
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                    />
                  </div>
                </div>

                {/* Public Website Widget */}
                <div className="rounded-xl border border-sky-200 dark:border-sky-500/30 bg-sky-50/50 dark:bg-slate-800/40 p-3.5 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-extrabold">Business Website Chatbox Widget</div>
                      <div className="text-[11px] text-gray-500 dark:text-slate-400">
                        Embed floating AI concierge + Store Finder on {activeBiz.name}&apos;s website.
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={togglingWidget}
                      onClick={() => void handleToggleBusinessWidget()}
                      className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                        activeBiz.widget_key
                          ? "bg-rose-50 text-rose-700 border border-rose-200"
                          : "bg-sky-600 text-white"
                      }`}
                    >
                      <ButtonLoader
                        busy={togglingWidget}
                        busyText="Updating..."
                        idleText={activeBiz.widget_key ? "Disable Widget" : "Enable Widget"}
                      />
                    </button>
                  </div>
                  {activeBiz.widget_key && (
                    <div className="flex items-center gap-2">
                      <input
                        readOnly
                        value={`<script src="${API_BASE}/embed/widget.js" data-key="${activeBiz.widget_key}" async></script>`}
                        className="flex-1 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-[11px] font-mono"
                      />
                      <button
                        type="button"
                        onClick={() => {
                          void navigator.clipboard?.writeText(
                            `<script src="${API_BASE}/embed/widget.js" data-key="${activeBiz.widget_key}" async></script>`
                          );
                          setNotice("Website widget embed script copied!");
                        }}
                        className="px-3 py-1.5 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer"
                      >
                        Copy
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
                  <button
                    type="submit"
                    disabled={savingConfig}
                    className="px-5 py-2.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                  >
                    <ButtonLoader
                      busy={savingConfig}
                      busyText="Saving Business Settings..."
                      idleText="Save Unified AI & Business APIs"
                    />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setConfirmNotes("");
                      setConfirmState({
                        title: `Rotate API Sync Secret for ${activeBiz.name}?`,
                        message: "Rotating invalidates the current Partner Sync Secret immediately. Update your server right away.",
                        confirmLabel: "Rotate Secret",
                        tone: "amber",
                        onConfirm: async () => {
                          const res = await apiFetch(
                            `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}`,
                            {
                              method: "PATCH",
                              headers: { "Content-Type": "application/json" },
                              body: JSON.stringify({ rotate_secret: true }),
                            }
                          );
                          const data = await res.json();
                          if (!res.ok) throw new Error(data.detail || "Rotation failed.");
                          setRevealedSecretCreds({
                            slug: activeBiz.slug,
                            name: activeBiz.name,
                            sync_secret: data.sync_secret,
                          });
                          setNotice("New Partner Sync Secret generated.");
                        },
                      });
                    }}
                    className="px-3.5 py-2 rounded-xl bg-amber-50 dark:bg-amber-950/40 text-amber-800 dark:text-amber-200 border border-amber-200 dark:border-amber-500/30 text-xs font-bold cursor-pointer"
                  >
                    Rotate Sync Secret
                  </button>
                </div>
              </form>
            )}

            {/* TAB 3: SUPPORT & SUPER ADMIN ESCALATIONS */}
            {activeTab === "support" && (
              <div className="space-y-4">
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-extrabold">Store Owner Support &amp; Super Admin Escalation</h2>
                    <p className="text-xs text-gray-500 dark:text-slate-400">
                      Handle support requests from {activeBiz.name} store owners, or escalate critical platform/technical issues straight to the Super Admin / Developer.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowEscalateModal(true)}
                    className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer"
                  >
                    Escalate Issue to Super Admin
                  </button>
                </div>

                {loadingHelp && helpRequests.length === 0 ? (
                  <CardGridSkeleton count={2} label="Loading support tickets..." />
                ) : helpRequests.length === 0 ? (
                  <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-8 text-center text-xs text-gray-500">
                    No support tickets from {activeBiz.name} stores yet.
                  </div>
                ) : (
                  <div className="grid sm:grid-cols-2 gap-3">
                    {helpRequests.map((hr) => (
                      <div
                        key={hr.id}
                        className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2 text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-extrabold">
                              {hr.business_name} {hr.store_code ? `(#${hr.store_code})` : ""}
                            </div>
                            <div className="text-[11px] text-gray-500">
                              {hr.requester_name} ({hr.requester_email}) | {hr.topic}
                            </div>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            {hr.escalated_to_super_admin && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800">
                                Escalated
                              </span>
                            )}
                            <span
                              className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                                hr.status === "resolved"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              {hr.status}
                            </span>
                          </div>
                        </div>
                        <p className="text-gray-700 dark:text-slate-200 bg-gray-50 dark:bg-slate-800/70 rounded-xl p-2.5">
                          {hr.message}
                        </p>
                        {hr.admin_notes && (
                          <p className="text-[11px] text-indigo-700 dark:text-indigo-300">
                            Notes: {hr.admin_notes}
                          </p>
                        )}
                        <div className="flex flex-wrap gap-2 pt-1">
                          {hr.status !== "resolved" && (
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmNotes("");
                                setConfirmState({
                                  title: `Mark Ticket #${hr.id} Resolved?`,
                                  message: `Resolve support request for ${hr.business_name}.`,
                                  confirmLabel: "Mark Resolved",
                                  tone: "emerald",
                                  withNotes: true,
                                  notesPlaceholder: "Optional resolution notes for the store owner...",
                                  onConfirm: async (notes) => {
                                    const res = await apiFetch(
                                      `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/help-requests/${hr.id}`,
                                      {
                                        method: "PATCH",
                                        headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ status: "resolved", admin_notes: notes || undefined }),
                                      }
                                    );
                                    if (!res.ok) throw new Error("Could not resolve ticket.");
                                    setNotice(`Ticket #${hr.id} marked resolved.`);
                                    await loadBizChildren(activeBiz.slug);
                                  },
                                });
                              }}
                              className="px-3 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-bold cursor-pointer"
                            >
                              Resolve
                            </button>
                          )}
                          {!hr.escalated_to_super_admin && (
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmNotes("");
                                setConfirmState({
                                  title: `Escalate Ticket #${hr.id} to Super Admin?`,
                                  message: "Forward this critical issue to the WhatsFlow Super Admin / Developer?",
                                  confirmLabel: "Escalate to Super Admin",
                                  tone: "indigo",
                                  withNotes: true,
                                  notesPlaceholder: "Explain what the Super Admin should inspect...",
                                  onConfirm: async (notes) => {
                                    const res = await apiFetch(
                                      `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/help-requests/${hr.id}/escalate`,
                                      {
                                        method: "POST",
                                        headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({
                                          topic: hr.topic,
                                          message: notes || "Escalated by Business Owner for Super Admin assistance.",
                                        }),
                                      }
                                    );
                                    if (!res.ok) throw new Error("Escalation failed.");
                                    setNotice(`Ticket #${hr.id} escalated to Super Admin.`);
                                    await loadBizChildren(activeBiz.slug);
                                  },
                                });
                              }}
                              className="px-3 py-1 rounded-lg bg-indigo-50 text-indigo-700 border border-indigo-200 text-[11px] font-bold cursor-pointer"
                            >
                              Escalate to Super Admin
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </main>

      {/* FLOATING COMPACT ACTIONS MENU */}
      {openStoreMenu && activeBiz && (
        <div
          className="fixed inset-0 z-50"
          onClick={() => setOpenStoreMenu(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{ top: openStoreMenu.top, right: openStoreMenu.right }}
            className="fixed w-56 bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 shadow-2xl p-1.5 text-xs font-bold space-y-0.5"
          >
            {openStoreMenu.store.owner_user_id && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    const s = openStoreMenu.store;
                    setOpenStoreMenu(null);
                    setEditingOwner({
                      userId: s.owner_user_id!,
                      storeName: s.name,
                      fullName: s.owner_name || "",
                      email: s.owner_email || "",
                      phone: s.owner_phone || "",
                    });
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl hover:bg-gray-100 dark:hover:bg-slate-800 cursor-pointer"
                >
                  Edit Store Owner Info
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const s = openStoreMenu.store;
                    setOpenStoreMenu(null);
                    setConfirmNotes("");
                    setConfirmState({
                      title: "Send Password Reset Link?",
                      message: `Send password reset email to ${s.owner_email} for ${s.name}?`,
                      confirmLabel: "Send Reset Email",
                      tone: "indigo",
                      onConfirm: async () => handleSendOwnerReset(s),
                    });
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl hover:bg-indigo-50 dark:hover:bg-indigo-950/40 text-indigo-700 dark:text-indigo-200 cursor-pointer"
                >
                  Send Password Reset
                </button>
              </>
            )}

            {!openStoreMenu.store.ai_enabled ? (
              <button
                type="button"
                onClick={() => {
                  const s = openStoreMenu.store;
                  setOpenStoreMenu(null);
                  copyUpgradeReminder(s);
                }}
                className="w-full text-left px-3 py-2 rounded-xl hover:bg-amber-50 dark:hover:bg-amber-950/40 text-amber-700 dark:text-amber-200 cursor-pointer"
              >
                Copy Upgrade Invite
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => {
                    const s = openStoreMenu.store;
                    setOpenStoreMenu(null);
                    const pausing = s.status === "active";
                    setConfirmNotes("");
                    setConfirmState({
                      title: pausing ? `Pause AI for "${s.name}"?` : `Resume AI for "${s.name}"?`,
                      message: pausing
                        ? "Temporarily pause WhatsApp AI replies for this store?"
                        : "Re-enable WhatsApp AI replies for this store?",
                      confirmLabel: pausing ? "Yes, Pause AI" : "Yes, Resume AI",
                      tone: pausing ? "amber" : "emerald",
                      onConfirm: async () => handleToggleStoreAi(s),
                    });
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl hover:bg-amber-50 dark:hover:bg-amber-950/40 text-amber-700 dark:text-amber-200 cursor-pointer"
                >
                  {openStoreMenu.store.status === "active" ? "Pause Store AI" : "Resume Store AI"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const s = openStoreMenu.store;
                    setOpenStoreMenu(null);
                    window.location.href = `/?biz=${s.id}`;
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl hover:bg-emerald-50 dark:hover:bg-emerald-950/40 text-emerald-700 dark:text-emerald-200 cursor-pointer"
                >
                  Open Store Workspace
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {/* EDIT STORE OWNER MODAL */}
      {editingOwner && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <form
            onSubmit={handleSaveOwnerEdit}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold">Help Update Store Owner ({editingOwner.storeName})</h3>
              <button
                type="button"
                onClick={() => setEditingOwner(null)}
                className="text-xs font-bold text-gray-400 cursor-pointer"
              >
                Close
              </button>
            </div>
            <p className="text-[11px] text-gray-500">
              Update profile details when requested by the store owner. Personal email notification toggles remain controlled exclusively by the Store Owner or Super Admin.
            </p>
            <div>
              <label className="block text-[11px] font-bold mb-1">Full Name</label>
              <input
                required
                value={editingOwner.fullName}
                onChange={(e) => setEditingOwner((p) => (p ? { ...p, fullName: e.target.value } : p))}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Email</label>
              <input
                type="email"
                required
                value={editingOwner.email}
                onChange={(e) => setEditingOwner((p) => (p ? { ...p, email: e.target.value } : p))}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Phone Number</label>
              <PhoneInput
                value={editingOwner.phone}
                onChange={(val) => setEditingOwner((p) => (p ? { ...p, phone: val } : p))}
                inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingOwner(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingOwnerEdit}
                className="px-4 py-2 rounded-xl bg-sky-600 text-white text-xs font-extrabold cursor-pointer"
              >
                <ButtonLoader busy={savingOwnerEdit} busyText="Saving..." idleText="Save Owner Info" />
              </button>
            </div>
          </form>
        </div>
      )}

      {/* REGISTER NEW BUSINESS MODAL */}
      {showRegisterModal && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <form
            onSubmit={handleRegisterBusiness}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold">Register New Business (SaaS / Platform App)</h3>
              <button
                type="button"
                onClick={() => setShowRegisterModal(false)}
                className="text-xs font-bold text-gray-400 cursor-pointer"
              >
                Close
              </button>
            </div>
            <p className="text-[11px] text-gray-500">
              Register a Business (for example, Kidaf) to connect your own store database APIs and give all your subscribers one unified AI assistant. New Businesses start Pending until Super Admin approves them.
            </p>
            <div>
              <label className="block text-[11px] font-bold mb-1">Business Name *</label>
              <input
                required
                minLength={2}
                value={newBizName}
                onChange={(e) => setNewBizName(e.target.value)}
                placeholder="e.g. Kidaf E-Commerce"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] font-bold mb-1">Slug (Optional)</label>
                <input
                  value={newBizSlug}
                  onChange={(e) => setNewBizSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""))}
                  placeholder="kidaf"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Unified AI Name</label>
                <input
                  value={newBizAssistant}
                  onChange={(e) => setNewBizAssistant(e.target.value)}
                  placeholder="Lina"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Platform Base URL (Optional)</label>
              <input
                value={newBizApiBase}
                onChange={(e) => setNewBizApiBase(e.target.value)}
                placeholder="https://kidaf.com"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Stores Sync Endpoint (Optional)</label>
              <input
                value={newBizTenantsUrl}
                onChange={(e) => setNewBizTenantsUrl(e.target.value)}
                placeholder="https://kidaf.com/api/whatsflow/tenants"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">AI WhatsApp Number (Optional)</label>
              <PhoneInput
                value={newBizWaNumber}
                onChange={(val) => setNewBizWaNumber(val)}
                inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowRegisterModal(false)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={registeringBiz}
                className="px-4 py-2 rounded-xl bg-sky-600 text-white text-xs font-extrabold cursor-pointer"
              >
                <ButtonLoader busy={registeringBiz} busyText="Submitting..." idleText="Register Business" />
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ESCALATE TO SUPER ADMIN MODAL */}
      {showEscalateModal && activeBiz && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <form
            onSubmit={handleDirectEscalate}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold">Escalate Critical Issue ({activeBiz.name})</h3>
              <button
                type="button"
                onClick={() => setShowEscalateModal(false)}
                className="text-xs font-bold text-gray-400 cursor-pointer"
              >
                Close
              </button>
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Topic</label>
              <select
                value={escTopic}
                onChange={(e) => setEscTopic(e.target.value)}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-bold"
              >
                <option value="api_and_sync">API Sync / Webhook Issue</option>
                <option value="whatsapp_gateway">WhatsApp Number / Gateway Issue</option>
                <option value="account_emergency">Store Owner Account Issue</option>
                <option value="platform_support">Other Platform Technical Support</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Details for Super Admin / Developer *</label>
              <textarea
                rows={4}
                required
                minLength={5}
                value={escMessage}
                onChange={(e) => setEscMessage(e.target.value)}
                placeholder="Describe what happened so the Super Admin / Developer can jump in..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowEscalateModal(false)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={sendingEscalation}
                className="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-extrabold cursor-pointer"
              >
                <ButtonLoader busy={sendingEscalation} busyText="Escalating..." idleText="Send to Super Admin" />
              </button>
            </div>
          </form>
        </div>
      )}

      {/* CONFIRMATION DIALOG */}
      {confirmState && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-sm p-5 space-y-3 shadow-2xl">
            <h3 className="text-sm font-extrabold">{confirmState.title}</h3>
            <p className="text-xs text-gray-600 dark:text-slate-300">{confirmState.message}</p>
            {confirmState.withNotes && (
              <textarea
                rows={3}
                value={confirmNotes}
                onChange={(e) => setConfirmNotes(e.target.value)}
                placeholder={confirmState.notesPlaceholder || "Optional notes..."}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            )}
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={confirmBusy}
                onClick={() => setConfirmState(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={confirmBusy}
                onClick={async () => {
                  setConfirmBusy(true);
                  try {
                    await confirmState.onConfirm(confirmNotes.trim());
                    setConfirmState(null);
                  } catch (err) {
                    setErrorMsg(err instanceof Error ? err.message : "Action failed.");
                    setConfirmState(null);
                  } finally {
                    setConfirmBusy(false);
                  }
                }}
                className={`px-4 py-2 rounded-xl text-white text-xs font-extrabold cursor-pointer ${
                  confirmState.tone === "rose"
                    ? "bg-rose-600 hover:bg-rose-700"
                    : confirmState.tone === "amber"
                    ? "bg-amber-600 hover:bg-amber-700"
                    : confirmState.tone === "emerald"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : "bg-indigo-600 hover:bg-indigo-700"
                }`}
              >
                <ButtonLoader busy={confirmBusy} busyText="Working..." idleText={confirmState.confirmLabel} />
              </button>
            </div>
          </div>
        </div>
      )}

      <AccountSettingsModal
        open={showAccountModal}
        onClose={() => setShowAccountModal(false)}
        onUpdated={() => loadPortalData(activeBiz?.slug)}
      />
    </div>
  );
}
