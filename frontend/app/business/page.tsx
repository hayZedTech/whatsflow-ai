"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import AccountSettingsModal from "../../components/AccountSettingsModal";
import { emitPopupAlert, emitToastAlert } from "../../components/AlertSystem";
import {
  ButtonLoader,
  CardGridSkeleton,
  SectionSyncBadge,
  TableSectionSkeleton,
} from "../../components/Loaders";
import LockScreen from "../../components/LockScreen";
import FileUploadDropzone from "../../components/FileUploadDropzone";
import Pagination from "../../components/Pagination";
import PasswordInput from "../../components/PasswordInput";
import PhoneInput from "../../components/PhoneInput";
import ResponsiveMobileCard from "../../components/ResponsiveMobileCard";
import UserProfileMenu from "../../components/UserProfileMenu";
import MessageLogPanel from "../../components/MessageLogPanel";
import AutomationControlsCard from "../../components/AutomationControlsCard";
import { StorePasskeyModal } from "../../components/StorePasskeyModal";
import ExportModal from "../../components/ExportModal";
import PortalCopilot from "../../components/PortalCopilot";
import type { ExportDataset } from "../../lib/exportUtils";
import { API_BASE, AuthStatus, apiFetch, clearOwnerToken, getOwnerToken } from "../../lib/auth";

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
  ai_tone?: string;
  widget_enabled?: boolean;
  has_vault_pin?: boolean;
  vault_reset_requested?: boolean;
  is_primary_owner?: boolean;
  primary_owner_email?: string | null;
  primary_owner_name?: string | null;
  has_public_knowledge_hook?: boolean;
  copilot_knowledge_url?: string;
  copilot_query_url?: string;
  logo_url?: string | null;
  chatbox_display_name?: string;
  effective_chatbox_display_name?: string;
  brand_initials?: string;
  subscription_plan?: "tier_1" | "tier_2" | "tier_3";
  subscription_plan_name?: string;
  feature_overrides?: Record<string, boolean>;
  enabled_features?: Record<string, boolean>;
}

interface PublicSaasFeatureItem {
  key: string;
  category?: string;
  category_key?: string;
  category_label: string;
  label: string;
  description: string;
}

interface PublicSaasPlan {
  key: string;
  name: string;
  badge: string;
  tagline: string;
  price_ngn: number;
  price_usd: number;
  billing_label?: string;
  features: Record<string, boolean>;
}

interface VaultKnowledgeSource {
  filename: string;
  chunk_count: number;
  updated_at: string | null;
  preview: string;
  source_url?: string | null;
}

interface CoOwnerRow {
  user_id: number;
  email: string;
  full_name: string;
  phone: string;
  email_verified: boolean;
  status: string;
  is_primary: boolean;
  created_at: string | null;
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
  is_claimed_by_me?: boolean;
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
  const [coOwners, setCoOwners] = useState<CoOwnerRow[]>([]);
  const [helpRequests, setHelpRequests] = useState<BusinessHelpRequest[]>([]);

  const [activeTab, setActiveTab] = useState<"stores" | "roles" | "config" | "messages" | "support">("stores");
  const [loadingBusinesses, setLoadingBusinesses] = useState(false);
  const [loadingStores, setLoadingStores] = useState(false);
  const [loadingCoOwners, setLoadingCoOwners] = useState(false);
  const [loadingHelp, setLoadingHelp] = useState(false);
  const selectedSlugRef = useRef<string>("");
  const portalReqEpochRef = useRef<number>(0);
  const childrenEpochRef = useRef<number>(0);

  useEffect(() => {
    selectedSlugRef.current = selectedSlug;
  }, [selectedSlug]);

  // Business Roles & AI Disclosure Permissions
  const [bizRolesCatalog, setBizRolesCatalog] = useState<Array<{ key: string; label: string; desc: string }>>([]);
  const [bizRolePerms, setBizRolePerms] = useState<Record<string, { permissions: string[]; ai_tone: string }>>({});
  const [savedBizRolePerms, setSavedBizRolePerms] = useState<Record<string, { permissions: string[]; ai_tone: string }>>({});
  const [bizCustomRules, setBizCustomRules] = useState<Array<{ id: number; perm_key: string; label: string; description: string }>>([]);
  const [loadingBizRoles, setLoadingBizRoles] = useState(false);
  const [selectedBizRoleKey, setSelectedBizRoleKey] = useState<string>("customer");
  const [savingBizRole, setSavingBizRole] = useState(false);
  const [newBizRoleName, setNewBizRoleName] = useState("");
  const [creatingBizRole, setCreatingBizRole] = useState(false);
  const [newRuleLabel, setNewRuleLabel] = useState("");
  const [newRuleDesc, setNewRuleDesc] = useState("");
  const [creatingRule, setCreatingRule] = useState(false);

  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    if (!errorMsg) return;
    emitPopupAlert({ variant: "error", title: "Attention", message: errorMsg });
    setErrorMsg("");
  }, [errorMsg]);

  useEffect(() => {
    if (!notice) return;
    emitToastAlert({ variant: "success", title: "Updated", message: notice });
    setNotice("");
  }, [notice]);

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
  const [cfgChatboxName, setCfgChatboxName] = useState("");
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [logoPreviewFailed, setLogoPreviewFailed] = useState(false);
  const [cfgTone, setCfgTone] = useState("formal");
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
  const [savingFieldKey, setSavingFieldKey] = useState<string | null>(null);
  const [togglingWidget, setTogglingWidget] = useState(false);

  // Security Vault & Co-Owners states
  const [unlockedVaultPin, setUnlockedVaultPin] = useState<string>("");
  const [vaultPinInput, setVaultPinInput] = useState("");
  const [setupPin, setSetupPin] = useState("");
  const [setupConfirmPin, setSetupConfirmPin] = useState("");
  const [vaultBusy, setVaultBusy] = useState(false);
  const [coOwnerEmail, setCoOwnerEmail] = useState("");
  const [coOwnerName, setCoOwnerName] = useState("");
  const [addingCoOwner, setAddingCoOwner] = useState(false);
  const [passkeyModal, setPasskeyModal] = useState<{
    store: BusinessStoreRow;
    mode: "claim" | "verify_open";
  } | null>(null);
  const [myPersonalStores, setMyPersonalStores] = useState<{ id: number; name: string; store_code?: string }[]>([]);

  // Vault-locked AI Brain & Public Knowledge state
  const [cfgKnowledgeHookUrl, setCfgKnowledgeHookUrl] = useState("");
  const [cfgCopilotKnowledgeUrl, setCfgCopilotKnowledgeUrl] = useState("");
  const [cfgCopilotQueryUrl, setCfgCopilotQueryUrl] = useState("");
  const [appModulesCount, setAppModulesCount] = useState(0);
  const [syncingAppModules, setSyncingAppModules] = useState(false);
  const [vaultKnowledgeSources, setVaultKnowledgeSources] = useState<VaultKnowledgeSource[]>([]);
  const [loadingVaultKnowledge, setLoadingVaultKnowledge] = useState(false);
  const [vaultKnowledgeLoaded, setVaultKnowledgeLoaded] = useState(false);
  const [testingHook, setTestingHook] = useState(false);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);
  const [hookTestPreview, setHookTestPreview] = useState<{
    ok: boolean;
    sections?: string[];
    preview?: string;
  } | null>(null);
  const [vaultFaqFilename, setVaultFaqFilename] = useState("platform_faq.txt");
  const [vaultFaqText, setVaultFaqText] = useState("");
  const [vaultPdfFile, setVaultPdfFile] = useState<File | null>(null);
  const [vaultWebUrl, setVaultWebUrl] = useState("");
  const [vaultWebFollow, setVaultWebFollow] = useState(true);
  const [uploadingVaultPdf, setUploadingVaultPdf] = useState(false);
  const [importingVaultUrl, setImportingVaultUrl] = useState(false);
  const [savingVaultFaq, setSavingVaultFaq] = useState(false);
  const [deletingKnowledgeName, setDeletingKnowledgeName] = useState<string | null>(null);

  // Register new Business modal
  const [showRegisterModal, setShowRegisterModal] = useState(false);
  const [newBizName, setNewBizName] = useState("");
  const [newBizSlug, setNewBizSlug] = useState("");
  const [newBizApiBase, setNewBizApiBase] = useState("");
  const [newBizTenantsUrl, setNewBizTenantsUrl] = useState("");
  const [newBizWaNumber, setNewBizWaNumber] = useState("");
  const [newBizPlan, setNewBizPlan] = useState<string>("tier_1");
  const [registeringBiz, setRegisteringBiz] = useState(false);
  const [publicPlans, setPublicPlans] = useState<Record<string, PublicSaasPlan> | null>(null);
  const [publicPlanOrder, setPublicPlanOrder] = useState<string[]>([]);
  const [publicFeatureCatalog, setPublicFeatureCatalog] = useState<PublicSaasFeatureItem[]>([]);
  const [loadingPublicPlans, setLoadingPublicPlans] = useState(false);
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

  const hasBizFeature = useCallback(
    (key: string) => {
      if (!activeBiz?.enabled_features) return true;
      return activeBiz.enabled_features[key] !== false;
    },
    [activeBiz]
  );

  const populateConfigForm = useCallback((biz: BusinessPortalPlatform | null) => {
    if (!biz) return;
    setCfgName(biz.name || "");
    setCfgChatboxName(biz.chatbox_display_name || "");
    setLogoPreviewFailed(false);
    setCfgTone(biz.ai_tone || "formal");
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

  function cloneRolesMap(src: Record<string, { permissions: string[]; ai_tone: string }>) {
    const out: Record<string, { permissions: string[]; ai_tone: string }> = {};
    for (const [k, v] of Object.entries(src || {})) {
      out[k] = {
        permissions: Array.isArray(v?.permissions) ? [...v.permissions] : [],
        ai_tone: v?.ai_tone || "formal",
      };
    }
    return out;
  }

  const dirtyBizRoleKeys = useMemo(() => {
    const keys = new Set([...Object.keys(bizRolePerms), ...Object.keys(savedBizRolePerms)]);
    const changed: string[] = [];
    keys.forEach((k) => {
      const cur = bizRolePerms[k];
      const sav = savedBizRolePerms[k];
      if (!cur || !sav) {
        changed.push(k);
        return;
      }
      if ((cur.ai_tone || "formal") !== (sav.ai_tone || "formal")) {
        changed.push(k);
        return;
      }
      const curSorted = [...(cur.permissions || [])].sort();
      const savSorted = [...(sav.permissions || [])].sort();
      if (curSorted.length !== savSorted.length || curSorted.some((p, i) => p !== savSorted[i])) {
        changed.push(k);
      }
    });
    return changed;
  }, [bizRolePerms, savedBizRolePerms]);

  const loadBizChildren = useCallback(async (slug: string) => {
    const reqEpoch = ++childrenEpochRef.current;
    if (!slug) {
      setStores([]);
      setCoOwners([]);
      setHelpRequests([]);
      setBizRolePerms({});
      setSavedBizRolePerms({});
      setBizCustomRules([]);
      return;
    }
    setLoadingStores(true);
    setLoadingCoOwners(true);
    setLoadingHelp(true);
    setLoadingBizRoles(true);
    try {
      const [sRes, hRes, cRes, rRes] = await Promise.all([
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/stores`),
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/help-requests`),
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/co-owners`),
        apiFetch(`/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/roles`),
      ]);
      if (reqEpoch !== childrenEpochRef.current) return;
      const errors: string[] = [];
      if (sRes.ok) setStores(await sRes.json());
      else errors.push("stores");
      if (hRes.ok) setHelpRequests(await hRes.json());
      else errors.push("support tickets");
      if (cRes.ok) setCoOwners(await cRes.json());
      else errors.push("co-owners");
      if (rRes.ok) {
        const rData = await rRes.json();
        setBizRolesCatalog(Array.isArray(rData.catalog) ? rData.catalog : []);
        const cloned = cloneRolesMap(rData.roles || {});
        setBizRolePerms(cloned);
        setSavedBizRolePerms(cloneRolesMap(cloned));
        setBizCustomRules(Array.isArray(rData.custom_permissions) ? rData.custom_permissions : []);
      } else {
        errors.push("role permissions");
      }
      if (errors.length > 0) {
        setErrorMsg(`Could not load ${errors.join(", ")} for this Business. Please refresh or try again.`);
      }
    } catch {
      if (reqEpoch === childrenEpochRef.current) {
        setErrorMsg("Network error loading Business details. Please retry.");
      }
    } finally {
      if (reqEpoch === childrenEpochRef.current) {
        setLoadingStores(false);
        setLoadingCoOwners(false);
        setLoadingHelp(false);
        setLoadingBizRoles(false);
      }
    }
  }, []);

  const loadPortalData = useCallback(
    async (preferredSlug?: string) => {
      const reqEpoch = ++portalReqEpochRef.current;
      setErrorMsg("");
      let hadWarmBoot = false;
      const tok = getOwnerToken();
      if (typeof window !== "undefined" && tok) {
        try {
          const cachedRaw = window.sessionStorage.getItem("whatsflow_biz_boot_v1");
          if (cachedRaw) {
            const parsed = JSON.parse(cachedRaw) as {
              authStatus?: AuthStatus;
              businesses?: BusinessPortalPlatform[];
              ts?: number;
            };
            if (
              parsed?.authStatus?.authenticated &&
              Array.isArray(parsed?.businesses) &&
              Date.now() - Number(parsed.ts || 0) < 180_000
            ) {
              hadWarmBoot = true;
              setAuthStatus(parsed.authStatus);
              setAuthenticated(true);
              setBusinesses(parsed.businesses);
              setAuthChecked(true);
              const curSlug = selectedSlugRef.current;
              const warmSlug =
                preferredSlug && parsed.businesses.some((b) => b.slug === preferredSlug)
                  ? preferredSlug
                  : curSlug && parsed.businesses.some((b) => b.slug === curSlug)
                  ? curSlug
                  : parsed.businesses[0]?.slug || "";
              if (warmSlug) {
                selectedSlugRef.current = warmSlug;
                setSelectedSlug(warmSlug);
                populateConfigForm(parsed.businesses.find((b) => b.slug === warmSlug) || parsed.businesses[0] || null);
              }
            }
          }
        } catch {
          // ignore cache error
        }
      }
      if (!hadWarmBoot) setLoadingBusinesses(true);
      try {
        const [stRes, bizListRes] = await Promise.all([
          apiFetch("/api/v1/auth/status"),
          tok ? apiFetch("/api/v1/business-portal/businesses") : Promise.resolve(null),
        ]);
        const stData: AuthStatus = await stRes.json();
        if (reqEpoch !== portalReqEpochRef.current) return;
        setAuthStatus(stData);
        if (!stData.authenticated) {
          setAuthenticated(false);
          return;
        }
        setAuthenticated(true);
        if ((stData.user?.active_ai_store_count || 0) > 0) {
          void apiFetch("/api/v1/businesses")
            .then(async (r) => (r.ok ? r.json() : []))
            .then((rows) => {
              if (reqEpoch === portalReqEpochRef.current && Array.isArray(rows)) {
                setMyPersonalStores(rows);
              }
            })
            .catch(() => {});
        } else {
          setMyPersonalStores([]);
        }
        const res = bizListRes ?? (await apiFetch("/api/v1/business-portal/businesses"));
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || "Could not load Business Owner portal.");
        }
        const list: BusinessPortalPlatform[] = await res.json();
        if (reqEpoch !== portalReqEpochRef.current) return;
        setBusinesses(list);
        if (typeof window !== "undefined") {
          try {
            window.sessionStorage.setItem(
              "whatsflow_biz_boot_v1",
              JSON.stringify({ authStatus: stData, businesses: list, ts: Date.now() })
            );
          } catch {
            // ignore quota error
          }
        }
        const curSlug = selectedSlugRef.current;
        const nextSlug =
          preferredSlug && list.some((b) => b.slug === preferredSlug)
            ? preferredSlug
            : curSlug && list.some((b) => b.slug === curSlug)
            ? curSlug
            : list[0]?.slug || "";
        selectedSlugRef.current = nextSlug;
        setSelectedSlug(nextSlug);
        const chosen = list.find((b) => b.slug === nextSlug) || list[0] || null;
        populateConfigForm(chosen);
        if (nextSlug) await loadBizChildren(nextSlug);
      } catch (err) {
        if (reqEpoch === portalReqEpochRef.current && !hadWarmBoot) {
          setErrorMsg(err instanceof Error ? err.message : "Failed loading Business Owner Console.");
        }
      } finally {
        if (reqEpoch === portalReqEpochRef.current) {
          setLoadingBusinesses(false);
          setAuthChecked(true);
        }
      }
    },
    [loadBizChildren, populateConfigForm]
  );

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("register") === "1") {
        timer = setTimeout(() => setShowRegisterModal(true), 0);
      }
    }
    void loadPortalData();
    setLoadingPublicPlans(true);
    void apiFetch("/api/v1/public/saas-plans")
      .then(async (r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.plans && typeof d.plans === "object") setPublicPlans(d.plans);
        if (Array.isArray(d?.plan_order)) {
          setPublicPlanOrder(d.plan_order);
          if (d.plan_order.length > 0) setNewBizPlan(d.plan_order[0]);
        }
        if (Array.isArray(d?.feature_catalog)) setPublicFeatureCatalog(d.feature_catalog);
      })
      .catch(() => {})
      .finally(() => setLoadingPublicPlans(false));
    return () => {
      if (timer) clearTimeout(timer);
    };
  }, [loadPortalData]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    function onExpired() {
      setAuthChecked(true);
      setAuthenticated(false);
      setBusinesses([]);
      setStores([]);
      setCoOwners([]);
      setUnlockedVaultPin("");
      setVaultKnowledgeSources([]);
      setVaultKnowledgeLoaded(false);
      emitPopupAlert({
        variant: "warning",
        title: "Session Expired",
        message: "Your session has expired. Please sign in again to continue.",
      });
    }
    window.addEventListener("whatsflow:session-expired", onExpired);
    return () => window.removeEventListener("whatsflow:session-expired", onExpired);
  }, []);

  useEffect(() => {
    const anyModalOpen =
      Boolean(confirmState) || Boolean(editingOwner) || showRegisterModal || showEscalateModal;
    if (!anyModalOpen) return;
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      if (confirmState && !confirmBusy) {
        setConfirmState(null);
      } else if (editingOwner && !savingOwnerEdit) {
        setEditingOwner(null);
      } else if (showRegisterModal && !registeringBiz) {
        setShowRegisterModal(false);
      } else if (showEscalateModal && !sendingEscalation) {
        setShowEscalateModal(false);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    confirmState,
    confirmBusy,
    editingOwner,
    savingOwnerEdit,
    showRegisterModal,
    registeringBiz,
    showEscalateModal,
    sendingEscalation,
  ]);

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

  const loadVaultKnowledge = useCallback(async (slug: string, pin: string) => {
    if (!slug) {
      setVaultKnowledgeSources([]);
      setCfgKnowledgeHookUrl("");
      setCfgCopilotKnowledgeUrl("");
      setCfgCopilotQueryUrl("");
      setAppModulesCount(0);
      setVaultKnowledgeLoaded(false);
      return;
    }
    setLoadingVaultKnowledge(true);
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(slug)}/knowledge`,
        {
          headers: pin ? { "X-Vault-Pin": pin } : undefined,
        }
      );
      if (res.ok) {
        const data = await res.json();
        setCfgKnowledgeHookUrl(data.public_knowledge_api_url || "");
        setCfgCopilotKnowledgeUrl(data.copilot_knowledge_url || "");
        setCfgCopilotQueryUrl(data.copilot_query_url || "");
        setAppModulesCount(Number(data.app_modules_count || 0));
        setVaultKnowledgeSources(Array.isArray(data.sources) ? data.sources : []);
        setVaultKnowledgeLoaded(true);
      } else {
        const err = await res.json().catch(() => ({}));
        setVaultKnowledgeLoaded(false);
        setErrorMsg(err.detail || "Could not load Vault knowledge sources.");
      }
    } finally {
      setLoadingVaultKnowledge(false);
    }
  }, []);

  async function handleSelectBusiness(nextSlug: string) {
    selectedSlugRef.current = nextSlug;
    setSelectedSlug(nextSlug);
    setStorePage(1);
    setOpenStoreMenu(null);
    setUnlockedVaultPin("");
    setVaultPinInput("");
    setVaultKnowledgeSources([]);
    setVaultKnowledgeLoaded(false);
    setCfgKnowledgeHookUrl("");
    setCfgCopilotKnowledgeUrl("");
    setCfgCopilotQueryUrl("");
    setAppModulesCount(0);
    setHookTestPreview(null);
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
          api_base_url: newBizApiBase.trim() || undefined,
          tenants_sync_url: newBizTenantsUrl.trim() || undefined,
          whatsapp_number: newBizWaNumber.trim() || undefined,
          subscription_plan: newBizPlan || "tier_1",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not register Business.");
      setShowRegisterModal(false);
      setNewBizName("");
      setNewBizSlug("");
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

  async function handleSaveBrandProfile(e: React.FormEvent) {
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
            chatbox_display_name: cfgChatboxName.trim(),
            ai_tone: cfgTone,
            welcome_message: cfgWelcome.trim(),
            business_summary: cfgSummary.trim(),
            escalation_phone: cfgEscalations.map((s) => s.trim()).filter(Boolean).slice(0, 5).join(", "),
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed saving Business profile.");
      setNotice(
        `Saved ${data.name}. Chatbox Branding & Business Profile updated cleanly.`
      );
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSavingConfig(false);
    }
  }

  async function handleUploadBusinessLogo(file: File | null) {
    if (!activeBiz || !file || uploadingLogo) return;
    setUploadingLogo(true);
    setErrorMsg("");
    setNotice("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/logo`,
        { method: "POST", body: fd }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not upload business logo.");
      setLogoPreviewFailed(false);
      setNotice(`Uploaded ${activeBiz.name} Chatbox Logo cleanly.`);
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Logo upload failed.");
    } finally {
      setUploadingLogo(false);
    }
  }

  async function handleRemoveBusinessLogo() {
    if (!activeBiz || uploadingLogo) return;
    setUploadingLogo(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/logo`,
        { method: "DELETE" }
      );
      if (!res.ok) throw new Error("Could not remove logo.");
      setNotice(`Removed custom logo for ${activeBiz.name}. Chatbox now displays initials.`);
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Remove failed.");
    } finally {
      setUploadingLogo(false);
    }
  }

  async function handleSaveVaultSettings() {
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
            whatsapp_display_number: cfgDisplayNumber.trim(),
            whatsapp_phone_id: cfgPhoneId.trim() || undefined,
            api_base_url: cfgApiBase.trim(),
            tenants_sync_url: cfgTenantsUrl.trim(),
            public_directory_url: cfgDirUrl.trim(),
            public_knowledge_api_url: vaultKnowledgeLoaded ? cfgKnowledgeHookUrl.trim() : undefined,
            copilot_knowledge_url: vaultKnowledgeLoaded ? cfgCopilotKnowledgeUrl.trim() : undefined,
            copilot_query_url: vaultKnowledgeLoaded ? cfgCopilotQueryUrl.trim() : undefined,
            webhook_url: cfgWebhookUrl.trim(),
            webhook_secret: cfgWebhookSecret.trim() || undefined,
            vault_pin: unlockedVaultPin || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating Sensitive Vault settings.");
      setCfgPhoneId("");
      setCfgWebhookSecret("");
      setNotice(`Sensitive API, AI Knowledge Hook, Webhook & Meta WhatsApp settings updated cleanly for ${data.name}.`);
      setBusinesses((prev) => prev.map((b) => (b.slug === activeBiz.slug ? { ...b, ...data } : b)));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSavingConfig(false);
    }
  }

  async function handlePatchSingleField(
    fieldKey: string,
    payload: Record<string, unknown>,
    successMsg: string,
    clearAfter?: Array<"phoneId" | "webhookSecret">
  ) {
    if (!activeBiz || savingConfig || savingFieldKey) return;
    setSavingFieldKey(fieldKey);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not save field.");
      if (clearAfter?.includes("phoneId")) setCfgPhoneId("");
      if (clearAfter?.includes("webhookSecret")) setCfgWebhookSecret("");
      setBusinesses((prev) => prev.map((b) => (b.slug === activeBiz.slug ? { ...b, ...data } : b)));
      setNotice(successMsg);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSavingFieldKey(null);
    }
  }

  async function putBusinessRoleConfig(roleKey: string, nextPerms: string[], nextTone: string) {
    if (!activeBiz) return null;
    const res = await apiFetch(
      `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/roles`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          role: roleKey,
          permissions: nextPerms,
          ai_tone: nextTone || "formal",
        }),
      }
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not update role permissions.");
    return {
      role: String(data.role || roleKey),
      config: {
        permissions: Array.isArray(data.permissions) ? data.permissions : [],
        ai_tone: data.ai_tone || nextTone || "formal",
      },
    };
  }

  async function handleSaveBizRolesChanges() {
    if (!activeBiz || savingBizRole) return;
    const keysToSave = dirtyBizRoleKeys.filter((k) => k in bizRolePerms);
    if (keysToSave.length === 0) return;
    setSavingBizRole(true);
    setErrorMsg("");
    try {
      const results = await Promise.all(
        keysToSave.map((rKey) => {
          const cfg = bizRolePerms[rKey] || { permissions: [], ai_tone: "formal" };
          return putBusinessRoleConfig(rKey, cfg.permissions || [], cfg.ai_tone || "formal");
        })
      );
      setBizRolePerms((prev) => {
        const next = { ...prev };
        results.forEach((res) => {
          if (res) next[res.role] = { permissions: [...res.config.permissions], ai_tone: res.config.ai_tone };
        });
        return next;
      });
      setSavedBizRolePerms((prev) => {
        const next = { ...prev };
        results.forEach((res) => {
          if (res) next[res.role] = { permissions: [...res.config.permissions], ai_tone: res.config.ai_tone };
        });
        return next;
      });
      const msg = `Saved AI disclosure permissions (${keysToSave.length} role${keysToSave.length > 1 ? "s" : ""}).`;
      setNotice(msg);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed saving role changes.");
    } finally {
      setSavingBizRole(false);
    }
  }

  async function handleCreateBizCustomRole(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !newBizRoleName.trim() || creatingBizRole) return;
    const cleanKey = newBizRoleName.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    if (cleanKey.length < 2) {
      setErrorMsg("Role name must have at least 2 alphanumeric characters.");
      return;
    }
    setCreatingBizRole(true);
    setErrorMsg("");
    try {
      const defaultPerms = ["share_pricing_plans", "share_public_stores", "share_support_contact", "share_onboarding_links", "chatbox_reply_sound"];
      const saved = await putBusinessRoleConfig(cleanKey, defaultPerms, "formal");
      if (saved) {
        setBizRolePerms((prev) => ({
          ...prev,
          [saved.role]: { permissions: [...saved.config.permissions], ai_tone: saved.config.ai_tone },
        }));
        setSavedBizRolePerms((prev) => ({
          ...prev,
          [saved.role]: { permissions: [...saved.config.permissions], ai_tone: saved.config.ai_tone },
        }));
      }
      setSelectedBizRoleKey(cleanKey);
      setNewBizRoleName("");
      setNotice(`Created custom role "${cleanKey.replace(/_/g, " ")}".`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not create role.");
    } finally {
      setCreatingBizRole(false);
    }
  }

  async function handleDeleteBizCustomRole(roleKey: string) {
    if (!activeBiz) return;
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/roles/${encodeURIComponent(roleKey)}`,
        { method: "DELETE" }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not delete role.");
      setBizRolePerms((prev) => {
        const next = { ...prev };
        delete next[roleKey];
        return next;
      });
      setSavedBizRolePerms((prev) => {
        const next = { ...prev };
        delete next[roleKey];
        return next;
      });
      if (selectedBizRoleKey === roleKey) setSelectedBizRoleKey("customer");
      setNotice(`Deleted custom role "${roleKey.replace(/_/g, " ")}".`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed.");
    }
  }

  async function handleAddBizCustomRule(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || newRuleLabel.trim().length < 2 || creatingRule) return;
    setCreatingRule(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/permissions`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            label: newRuleLabel.trim(),
            description: newRuleDesc.trim(),
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not add custom rule.");
      setBizCustomRules((prev) => [...prev, data]);
      setNewRuleLabel("");
      setNewRuleDesc("");
      setNotice(`Added custom disclosure rule "${data.label}". Toggle it ON or OFF for each role below.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed creating rule.");
    } finally {
      setCreatingRule(false);
    }
  }

  async function handleDeleteBizCustomRule(permKey: string, label: string) {
    if (!activeBiz) return;
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/permissions/${encodeURIComponent(permKey)}`,
        { method: "DELETE" }
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Could not delete custom rule.");
      }
      setBizCustomRules((prev) => prev.filter((r) => r.perm_key !== permKey));
      setBizRolePerms((prev) => {
        const next: typeof prev = {};
        for (const [k, v] of Object.entries(prev)) {
          next[k] = {
            ...v,
            permissions: (v.permissions || []).filter((p) => p !== permKey),
          };
        }
        return next;
      });
      setSavedBizRolePerms((prev) => {
        const next: typeof prev = {};
        for (const [k, v] of Object.entries(prev)) {
          next[k] = {
            ...v,
            permissions: (v.permissions || []).filter((p) => p !== permKey),
          };
        }
        return next;
      });
      setNotice(`Removed custom rule "${label}".`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed.");
    }
  }

  async function handleSetupVaultPin(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || vaultBusy) return;
    if (setupPin.trim() !== setupConfirmPin.trim()) {
      setErrorMsg("Vault Passcode and Confirm Passcode do not match.");
      return;
    }
    setVaultBusy(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/vault/setup`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin: setupPin.trim(), confirm_pin: setupConfirmPin.trim() }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not create Vault Passcode.");
      const createdPin = setupPin.trim();
      setUnlockedVaultPin(createdPin);
      setSetupPin("");
      setSetupConfirmPin("");
      setNotice("Security Vault Passcode created and unlocked.");
      await loadPortalData(activeBiz.slug);
      await loadVaultKnowledge(activeBiz.slug, createdPin);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Setup failed.");
    } finally {
      setVaultBusy(false);
    }
  }

  async function handleVerifyVaultPin(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !vaultPinInput.trim() || vaultBusy) return;
    setVaultBusy(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/vault/verify`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin: vaultPinInput.trim() }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Incorrect Vault Passcode.");
      const validPin = vaultPinInput.trim();
      setUnlockedVaultPin(validPin);
      setVaultPinInput("");
      await loadVaultKnowledge(activeBiz.slug, validPin);
      setNotice("Security Vault unlocked.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Unlock failed.");
    } finally {
      setVaultBusy(false);
    }
  }

  async function handleRequestVaultReset() {
    if (!activeBiz || vaultBusy) return;
    setVaultBusy(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/vault/request-reset`,
        { method: "POST" }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not submit reset request.");
      setNotice(data.message || "Reset request sent to Super Admin.");
      await loadPortalData(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reset request failed.");
    } finally {
      setVaultBusy(false);
    }
  }

  async function handleTestKnowledgeHook() {
    if (!activeBiz || !cfgKnowledgeHookUrl.trim() || testingHook) return;
    setTestingHook(true);
    setErrorMsg("");
    setHookTestPreview(null);
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/knowledge/test-hook`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(unlockedVaultPin ? { "X-Vault-Pin": unlockedVaultPin } : {}),
          },
          body: JSON.stringify({
            url: cfgKnowledgeHookUrl.trim(),
            vault_pin: unlockedVaultPin || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Hook test failed.");
      setHookTestPreview({
        ok: true,
        sections: Array.isArray(data.sections) ? data.sections : [],
        preview: data.preview || "",
      });
      setNotice("Live Public Knowledge Hook responded cleanly! Click Save Sensitive API & Knowledge Settings to lock it in.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not reach Public Knowledge Hook.");
    } finally {
      setTestingHook(false);
    }
  }

  async function handleUploadVaultFaq(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || vaultFaqText.trim().length < 10 || savingVaultFaq) return;
    setSavingVaultFaq(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/knowledge/text`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(unlockedVaultPin ? { "X-Vault-Pin": unlockedVaultPin } : {}),
          },
          body: JSON.stringify({
            filename: vaultFaqFilename.trim() || "platform_faq.txt",
            raw_text: vaultFaqText.trim(),
            vault_pin: unlockedVaultPin || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not index FAQ knowledge.");
      setVaultFaqText("");
      await loadVaultKnowledge(activeBiz.slug, unlockedVaultPin);
      setNotice(`Indexed "${data.filename}" (${data.chunks_stored} chunks) into ${activeBiz.name}'s AI Brain.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed indexing FAQ.");
    } finally {
      setSavingVaultFaq(false);
    }
  }

  async function handleUploadVaultPdf(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !vaultPdfFile || uploadingVaultPdf) return;
    setUploadingVaultPdf(true);
    setErrorMsg("");
    setNotice("");
    try {
      const fd = new FormData();
      fd.append("file", vaultPdfFile);
      if (unlockedVaultPin) fd.append("vault_pin", unlockedVaultPin);
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/knowledge/pdf`,
        {
          method: "POST",
          headers: unlockedVaultPin ? { "X-Vault-Pin": unlockedVaultPin } : undefined,
          body: fd,
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not upload Public Knowledge PDF.");
      setVaultPdfFile(null);
      await loadVaultKnowledge(activeBiz.slug, unlockedVaultPin);
      setNotice(`Indexed PDF "${data.filename}" (${data.chunks_stored} chunks) into ${activeBiz.name}'s AI Brain.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "PDF upload failed.");
    } finally {
      setUploadingVaultPdf(false);
    }
  }

  async function handleImportVaultUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !vaultWebUrl.trim() || importingVaultUrl) return;
    setImportingVaultUrl(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/knowledge/url`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(unlockedVaultPin ? { "X-Vault-Pin": unlockedVaultPin } : {}),
          },
          body: JSON.stringify({
            url: vaultWebUrl.trim(),
            follow_links: vaultWebFollow,
            vault_pin: unlockedVaultPin || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Website import failed.");
      setVaultWebUrl("");
      await loadVaultKnowledge(activeBiz.slug, unlockedVaultPin);
      setNotice(`Imported ${data.pages_indexed?.length || 1} page(s) (${data.chunks_stored} chunks) into ${activeBiz.name}'s AI Brain.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Website import failed.");
    } finally {
      setImportingVaultUrl(false);
    }
  }

  async function handleDeleteVaultSource(filename: string) {
    if (!activeBiz) return;
    setDeletingKnowledgeName(filename);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/knowledge/source?filename=${encodeURIComponent(filename)}`,
        {
          method: "DELETE",
          headers: unlockedVaultPin ? { "X-Vault-Pin": unlockedVaultPin } : undefined,
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not remove knowledge source.");
      setVaultKnowledgeSources((prev) => prev.filter((s) => s.filename !== filename));
      setNotice(`Removed "${filename}" from ${activeBiz.name}'s AI Brain.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed.");
    } finally {
      setDeletingKnowledgeName(null);
    }
  }

  async function handleAddCoOwner(e: React.FormEvent) {
    e.preventDefault();
    if (!activeBiz || !coOwnerEmail.trim() || addingCoOwner) return;
    setAddingCoOwner(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/co-owners`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: coOwnerEmail.trim(), full_name: coOwnerName.trim() || undefined }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not add Co-Owner.");
      setCoOwnerEmail("");
      setCoOwnerName("");
      setNotice(`Added ${data.full_name || data.email} as Co-Owner of ${activeBiz.name}.`);
      await loadBizChildren(activeBiz.slug);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not add Co-Owner.");
    } finally {
      setAddingCoOwner(false);
    }
  }

  async function handleRemoveCoOwner(userId: number) {
    if (!activeBiz) return;
    setErrorMsg("");
    const res = await apiFetch(
      `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/co-owners/${userId}`,
      { method: "DELETE" }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Could not remove Co-Owner.");
    setNotice("Co-Owner removed.");
    await loadBizChildren(activeBiz.slug);
  }

  async function executeToggleBusinessWidget(enable: boolean) {
    if (!activeBiz || togglingWidget) return;
    setTogglingWidget(true);
    setErrorMsg("");
    try {
      const res = await apiFetch(
        `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            enable_public_widget: enable,
            vault_pin: unlockedVaultPin || undefined,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not update website widget.");
      setNotice(
        enable
          ? "Website Chatbox Widget enabled and visible cleanly."
          : "Website Chatbox Widget disabled and hidden for maintenance."
      );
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

  const totalStorePages = Math.max(1, Math.ceil(filteredStores.length / storePageSize));
  const safeStorePage = Math.min(Math.max(1, storePage), totalStorePages);

  useEffect(() => {
    if (storePage !== safeStorePage) setStorePage(safeStorePage);
  }, [storePage, safeStorePage]);

  const pagedStores = useMemo(() => {
    const start = (safeStorePage - 1) * storePageSize;
    return filteredStores.slice(start, start + storePageSize);
  }, [filteredStores, safeStorePage, storePageSize]);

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
                  <>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                        activeBiz.status === "active"
                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                          : "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                      }`}
                    >
                      {activeBiz.status === "pending_review" ? "Pending Admin Approval" : activeBiz.status}
                    </span>
                    <span className="px-2.5 py-0.5 rounded-full text-[10px] font-extrabold bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                      Plan: {activeBiz.subscription_plan_name || "WhatsFlow Scale"}
                    </span>
                  </>
                )}
              </div>
              <p className="text-[11px] text-gray-500 dark:text-slate-400 truncate">
                Manage your Businesses, Chatbox Branding, APIs &amp; Store Owners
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
                  const dirtyWarn =
                    dirtyBizRoleKeys.length > 0
                      ? ` You have unsaved role permission changes (${dirtyBizRoleKeys.length} role${dirtyBizRoleKeys.length > 1 ? "s" : ""}) that will be discarded.`
                      : "";
                  setConfirmNotes("");
                  setConfirmState({
                    title: "Switch Business?",
                    message: `Switch from "${activeBiz?.name}" to "${target?.name || next}"?${dirtyWarn}`,
                    confirmLabel: "Switch Business",
                    tone: dirtyBizRoleKeys.length > 0 ? "amber" : "indigo",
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
              myPersonalStores.length > 1 ? (
                <select
                  value=""
                  aria-label="Switch to one of my stores"
                  onChange={(e) => {
                    const pickedId = Number(e.target.value);
                    if (!pickedId) return;
                    const picked = myPersonalStores.find((s) => s.id === pickedId);
                    if (!picked) return;
                    setConfirmNotes("");
                    setConfirmState({
                      title: `Open "${picked.name}"?`,
                      message: `Switch from Business Owner Console to ${picked.name}?`,
                      confirmLabel: "Open Store Workspace",
                      tone: "emerald",
                      onConfirm: async () => {
                        window.location.href = `/?biz=${picked.id}`;
                      },
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer max-w-[230px]"
                >
                  <option value="">My Stores ({myPersonalStores.length}) ▾</option>
                  {myPersonalStores.map((s) => (
                    <option key={s.id} value={s.id} className="bg-white text-gray-900">
                      {s.name}{s.store_code ? ` (#${s.store_code})` : ""}
                    </option>
                  ))}
                </select>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    const targetUrl = myPersonalStores.length === 1 ? `/?biz=${myPersonalStores[0].id}` : "/";
                    setConfirmNotes("");
                    setConfirmState({
                      title: "Switch to Store Workspace?",
                      message: "Switch from Business Owner Console to your personal Store Owner Workspace?",
                      confirmLabel: "Open Store Workspace",
                      tone: "emerald",
                      onConfirm: async () => {
                        window.location.href = targetUrl;
                      },
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
                >
                  {myPersonalStores.length === 1 ? `My Store (${myPersonalStores[0].name})` : "My Store Workspace"}
                </button>
              )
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
        {revealedSecretCreds && (
          <div className="rounded-2xl border border-emerald-300 dark:border-emerald-500/40 bg-emerald-50 dark:bg-emerald-950/40 p-4 space-y-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <strong className="text-emerald-900 dark:text-emerald-100">
                API Integration Secret for {revealedSecretCreds.name} ({revealedSecretCreds.slug})
              </strong>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard?.writeText(revealedSecretCreds.sync_secret);
                    setNotice("API Sync Secret copied to clipboard!");
                  }}
                  className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold cursor-pointer"
                >
                  Copy Secret
                </button>
                <button
                  type="button"
                  onClick={() => setRevealedSecretCreds(null)}
                  className="font-bold text-emerald-700 dark:text-emerald-300 cursor-pointer"
                >
                  Dismiss
                </button>
              </div>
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
              A Business represents your SaaS app, platform, or store network. Once registered and approved by Super Admin, you can connect your APIs, customize your chatbox branding, and sync your store owners automatically.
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
                  step: "2. Chatbox Branding",
                  done: Boolean(activeBiz.chatbox_display_name || activeBiz.logo_url || activeBiz.welcome_message),
                  sub: activeBiz.chatbox_display_name || activeBiz.effective_chatbox_display_name || activeBiz.name,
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
                  { id: "roles" as const, label: "Roles & Permissions", badge: 0 },
                  { id: "config" as const, label: "Unified AI & Business APIs", badge: 0 },
                  { id: "messages" as const, label: "Message Log", badge: 0 },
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
                hasBizFeature("feature_partner_store_sync") ? (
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
                ) : (
                  <span className="px-3 py-1.5 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/50 text-amber-900 dark:text-amber-200 text-[11px] font-bold">
                    Store Auto-Sync requires higher WhatsFlow plan
                  </span>
                )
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
                  <div className="flex items-center gap-2 shrink-0">
                    <SectionSyncBadge busy={loadingStores && stores.length > 0} label="Refreshing stores..." />
                    <button
                      type="button"
                      disabled={!hasBizFeature("feature_data_exports") || filteredStores.length === 0}
                      title={!hasBizFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to unlock data exports" : undefined}
                      onClick={() =>
                        setExportDataset({
                          title: `${activeBiz.name} Synced Stores`,
                          filenameBase: `whatsflow_${activeBiz.slug}_stores`,
                          sheetName: "Synced Stores",
                          rows: filteredStores,
                          columns: [
                            { header: "Store Name", accessor: (s: BusinessStoreRow) => s.name, width: 22 },
                            { header: "Store Code", accessor: (s: BusinessStoreRow) => `#${s.store_code}`, width: 15 },
                            { header: "Owner", accessor: (s: BusinessStoreRow) => s.owner_name || "Unassigned", width: 18 },
                            { header: "Owner Email", accessor: (s: BusinessStoreRow) => s.owner_email || "", width: 22 },
                            { header: "Owner Phone", accessor: (s: BusinessStoreRow) => s.owner_phone || "", width: 15 },
                            { header: "Plan", accessor: (s: BusinessStoreRow) => s.plan_tier, width: 12 },
                            { header: "Status", accessor: (s: BusinessStoreRow) => s.status, width: 12 },
                            { header: "AI Active", accessor: (s: BusinessStoreRow) => s.ai_enabled, width: 10 },
                            { header: "Directory", accessor: (s: BusinessStoreRow) => (s.directory_visible ? "Public" : "Private"), width: 10 },
                            { header: "Messages (Mo)", accessor: (s: BusinessStoreRow) => s.messages_this_month, width: 12 },
                            { header: "Staff", accessor: (s: BusinessStoreRow) => s.staff_count, width: 8 },
                          ],
                        })
                      }
                      className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40"
                    >
                      {hasBizFeature("feature_data_exports") ? "Export" : "Export (Upgrade Plan)"}
                    </button>
                  </div>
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
                                : [
                                    {
                                      label: s.status === "active" ? "Pause Store AI" : "Resume Store AI",
                                      variant: "warning" as const,
                                      onClick: () => {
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
                                      },
                                    },
                                    {
                                      label: s.is_claimed_by_me ? "Open Store" : "Open Store (OTP)",
                                      variant: "primary" as const,
                                      onClick: () => {
                                        if (s.is_claimed_by_me) {
                                          window.location.href = `/?biz=${s.id}`;
                                        } else {
                                          setPasskeyModal({ store: s, mode: "verify_open" });
                                        }
                                      },
                                    },
                                    ...(!s.is_claimed_by_me
                                      ? [
                                          {
                                            label: "Mark as My Store",
                                            variant: "secondary" as const,
                                            onClick: () => setPasskeyModal({ store: s, mode: "claim" }),
                                          },
                                        ]
                                      : []),
                                  ]),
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
                                        const menuHeight = 250;
                                        const top =
                                          rect.bottom + menuHeight > window.innerHeight
                                            ? Math.max(12, rect.top - menuHeight - 6)
                                            : Math.max(12, rect.bottom + 6);
                                        setOpenStoreMenu((prev) =>
                                          prev?.store.id === s.id
                                            ? null
                                            : {
                                                store: s,
                                                top,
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
                    </div>

                    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
                      <Pagination
                        currentPage={safeStorePage}
                        totalItems={filteredStores.length}
                        pageSize={storePageSize}
                        onPageChange={setStorePage}
                        onPageSizeChange={(sz) => {
                          setStorePageSize(sz);
                          setStorePage(1);
                        }}
                        itemName="stores"
                      />
                    </div>
                  </>
                )}
              </div>
            )}

            {/* TAB 2: BUSINESS ROLES & AI PERMISSIONS */}
            {activeTab === "roles" && (() => {
              const baseRoleOrder = ["customer", "store_owner", "business_owner"];
              const defaultRolesSet = new Set(baseRoleOrder);
              const roleLabelsMap: Record<string, { title: string; subtitle: string }> = {
                customer: {
                  title: "Public Visitors / Customers",
                  subtitle: "Website chatbox & public WhatsApp visitors",
                },
                store_owner: {
                  title: "Store Owners",
                  subtitle: `Synced store owners under ${activeBiz.name}`,
                },
                business_owner: {
                  title: "Business Owners & Co-Owners",
                  subtitle: "Platform admins & co-owners",
                },
              };
              const orderedRoles = baseRoleOrder
                .filter((k) => k in bizRolePerms)
                .concat(Object.keys(bizRolePerms).filter((k) => !baseRoleOrder.includes(k)));
              const activeRoleKey = bizRolePerms[selectedBizRoleKey] ? selectedBizRoleKey : (orderedRoles[0] || "customer");
              const currentRoleCfg = bizRolePerms[activeRoleKey] || { permissions: [], ai_tone: "formal" };
              const activePerms = currentRoleCfg.permissions || [];
              const allRuleItems = [
                ...bizRolesCatalog.filter((item) => item.key !== "view_platform_stats" || activeRoleKey === "business_owner" || !defaultRolesSet.has(activeRoleKey)),
                ...bizCustomRules.map((cr) => ({
                  key: cr.perm_key,
                  label: cr.label,
                  desc: cr.description || `Allow the AI to share details about ${cr.label}.`,
                  isCustom: true,
                })),
              ];
              const hiddenItems = allRuleItems.filter((r) => r.key !== "chatbox_reply_sound" && !activePerms.includes(r.key));

              return (
                <div className="space-y-4">
                  <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <h2 className="text-sm font-extrabold">
                            {activeBiz.name} Roles &amp; AI Disclosure Permissions
                          </h2>
                          <SectionSyncBadge busy={loadingBizRoles} label="Syncing Roles..." />
                        </div>
                        <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">
                          Control exactly what the AI is allowed to share for each audience. Anything toggled OFF stays private: the AI will generalize cleanly and offer to connect the user with Support or an Admin (for example via WhatsApp).
                        </p>
                      </div>
                      <form onSubmit={handleCreateBizCustomRole} className="flex items-center gap-2">
                        <input
                          value={newBizRoleName}
                          onChange={(e) => setNewBizRoleName(e.target.value)}
                          placeholder="Custom role (e.g. Sales Partner)"
                          className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                        />
                        <button
                          type="submit"
                          disabled={creatingBizRole || !newBizRoleName.trim()}
                          className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                        >
                          <ButtonLoader busy={creatingBizRole} busyText="Adding..." idleText="+ Custom Role" />
                        </button>
                      </form>
                    </div>

                    {loadingBizRoles && orderedRoles.length === 0 ? (
                      <CardGridSkeleton count={3} label="Loading roles & permissions..." />
                    ) : (
                      <>
                        {/* Role Selector Cards */}
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                          {orderedRoles.map((rKey) => {
                            const meta = roleLabelsMap[rKey];
                            const selected = rKey === activeRoleKey;
                            const rPermsCount = (bizRolePerms[rKey]?.permissions || []).length;
                            return (
                              <div
                                key={rKey}
                                className={`rounded-xl border p-3 transition flex items-start justify-between gap-2 ${
                                  selected
                                    ? "bg-sky-50/90 dark:bg-sky-950/40 border-sky-400 dark:border-sky-500 ring-1 ring-sky-400/50"
                                    : "bg-gray-50/70 dark:bg-slate-800/50 border-gray-200 dark:border-slate-700 hover:border-sky-300"
                                }`}
                              >
                                <button
                                  type="button"
                                  onClick={() => setSelectedBizRoleKey(rKey)}
                                  className="text-left min-w-0 flex-1 cursor-pointer"
                                >
                                  <div className="text-xs font-extrabold text-gray-900 dark:text-white truncate">
                                    {meta?.title || rKey.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())}
                                  </div>
                                  <div className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5 truncate">
                                    {meta?.subtitle || "Custom Business AI role"}
                                  </div>
                                  <div className="text-[10px] font-bold text-sky-700 dark:text-sky-300 mt-1">
                                    {rPermsCount} allowed rule(s)
                                  </div>
                                </button>
                                {!defaultRolesSet.has(rKey) && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setConfirmNotes("");
                                      setConfirmState({
                                        title: `Delete Custom Role "${rKey.replace(/_/g, " ")}"?`,
                                        message: "Delete this custom Business AI role and its permission settings?",
                                        confirmLabel: "Yes, Delete Role",
                                        tone: "rose",
                                        onConfirm: async () => handleDeleteBizCustomRole(rKey),
                                      });
                                    }}
                                    className="px-2 py-0.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[10px] font-bold cursor-pointer shrink-0"
                                  >
                                    Delete
                                  </button>
                                )}
                              </div>
                            );
                          })}
                        </div>

                        {/* Role AI Tone + Behavior Preview */}
                        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-center rounded-xl border border-gray-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/40 p-3.5">
                          <div className="lg:col-span-5 space-y-1">
                            <label className="block text-[11px] font-extrabold uppercase tracking-wide">
                              AI Tone for {roleLabelsMap[activeRoleKey]?.title || activeRoleKey.replace(/_/g, " ")}
                            </label>
                            <div className="flex items-center gap-2">
                              <select
                                value={currentRoleCfg.ai_tone || "formal"}
                                onChange={(e) => {
                                  const nextTone = e.target.value;
                                  setBizRolePerms((prev) => ({
                                    ...prev,
                                    [activeRoleKey]: {
                                      permissions: prev[activeRoleKey]?.permissions || activePerms,
                                      ai_tone: nextTone,
                                    },
                                  }));
                                }}
                                disabled={savingBizRole}
                                className="flex-1 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-semibold"
                              >
                                <option value="formal">Formal / Corporate</option>
                                <option value="friendly_lagos">Warm &amp; Friendly</option>
                                <option value="concise">Short &amp; Concise</option>
                                <option value="luxury">Luxury Concierge</option>
                                <option value="informal">Casual &amp; Relaxed</option>
                                <option value="playful">Funny &amp; Playful</option>
                              </select>
                            </div>
                          </div>
                          <div className="lg:col-span-7 rounded-xl bg-white dark:bg-slate-900 border border-amber-200 dark:border-amber-500/30 p-3 text-[11px]">
                            {hiddenItems.length === 0 ? (
                              <div className="text-emerald-700 dark:text-emerald-300 font-semibold">
                                All listed categories are currently <strong>Allowed</strong> for this role. Flip any toggle below to hide sensitive info from the AI.
                              </div>
                            ) : (
                              <div className="space-y-1">
                                <div className="font-extrabold text-amber-800 dark:text-amber-300">
                                  Hidden from {roleLabelsMap[activeRoleKey]?.title || activeRoleKey} ({hiddenItems.length}):
                                </div>
                                <div className="text-gray-600 dark:text-slate-300">
                                  {hiddenItems.map((h) => h.label).join(", ")} &rarr; AI generalizes politely and invites the user to contact Support or an Admin via WhatsApp.
                                </div>
                              </div>
                            )}
                          </div>
                        </div>

                        {/* Disclosure Toggle Switches Grid */}
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          {allRuleItems.map((rule) => {
                            const allowed = activePerms.includes(rule.key);
                            const isCustomRule = Boolean("isCustom" in rule && rule.isCustom);
                            return (
                              <div
                                key={rule.key}
                                className={`rounded-2xl border p-3.5 flex items-start justify-between gap-3 transition ${
                                  allowed
                                    ? "bg-white dark:bg-slate-900 border-emerald-200 dark:border-emerald-500/30"
                                    : "bg-amber-50/40 dark:bg-slate-800/60 border-amber-200 dark:border-amber-500/30"
                                }`}
                              >
                                <div className="min-w-0 space-y-1">
                                  <div className="flex items-center gap-2 flex-wrap">
                                    <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                                      {rule.label}
                                    </span>
                                    <span
                                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                                        allowed
                                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                                          : "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                                      }`}
                                    >
                                      {allowed
                                        ? "Allowed"
                                        : rule.key === "chatbox_reply_sound"
                                        ? "Sound Off"
                                        : "Hidden -> Support"}
                                    </span>
                                  </div>
                                  <p className="text-[11px] text-gray-500 dark:text-slate-300 leading-relaxed">
                                    {rule.desc}
                                  </p>
                                  {isCustomRule && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setConfirmNotes("");
                                        setConfirmState({
                                          title: `Remove Custom Rule "${rule.label}"?`,
                                          message: `Delete "${rule.label}" from ${activeBiz.name} disclosure controls?`,
                                          confirmLabel: "Yes, Remove Rule",
                                          tone: "rose",
                                          onConfirm: async () => handleDeleteBizCustomRule(rule.key, rule.label),
                                        });
                                      }}
                                      className="text-[10px] font-bold text-rose-600 dark:text-rose-400 hover:underline cursor-pointer"
                                    >
                                      Remove Custom Rule
                                    </button>
                                  )}
                                </div>

                                <button
                                  type="button"
                                  role="switch"
                                  aria-checked={allowed}
                                  disabled={savingBizRole}
                                  onClick={() => {
                                    setBizRolePerms((prev) => {
                                      const curCfg = prev[activeRoleKey] || { permissions: activePerms, ai_tone: "formal" };
                                      const curList = curCfg.permissions || [];
                                      const isOn = curList.includes(rule.key);
                                      const nextPerms = isOn
                                        ? curList.filter((p) => p !== rule.key)
                                        : [...curList, rule.key];
                                      return {
                                        ...prev,
                                        [activeRoleKey]: {
                                          permissions: nextPerms,
                                          ai_tone: curCfg.ai_tone || "formal",
                                        },
                                      };
                                    });
                                  }}
                                  className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-100 ease-in-out disabled:opacity-50 ${
                                    allowed ? "bg-emerald-600" : "bg-slate-300 dark:bg-slate-700"
                                  }`}
                                >
                                  <span
                                    className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-sm ring-0 transition duration-100 ease-in-out ${
                                      allowed ? "translate-x-5" : "translate-x-0"
                                    }`}
                                  />
                                </button>
                              </div>
                            );
                          })}
                        </div>

                        {/* Batch Save Changes Bar */}
                        <div
                          className={`rounded-xl border px-4 py-3 flex flex-wrap items-center justify-between gap-3 ${
                            dirtyBizRoleKeys.length > 0
                              ? "bg-amber-50/70 dark:bg-amber-950/20 border-amber-300 dark:border-amber-500/40"
                              : "bg-slate-50/70 dark:bg-slate-800/40 border-gray-200 dark:border-slate-700"
                          }`}
                        >
                          <div className="text-xs font-semibold text-gray-700 dark:text-slate-200">
                            {dirtyBizRoleKeys.length > 0 ? (
                              <span className="text-amber-800 dark:text-amber-300 font-bold">
                                Unsaved changes across {dirtyBizRoleKeys.length} role{dirtyBizRoleKeys.length > 1 ? "s" : ""}. Click Save Changes when ready.
                              </span>
                            ) : (
                              <span className="text-gray-500 dark:text-slate-400">
                                Flip toggles above as needed, then save all changes together.
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-2">
                            {dirtyBizRoleKeys.length > 0 && (
                              <button
                                type="button"
                                disabled={savingBizRole}
                                onClick={() => setBizRolePerms(cloneRolesMap(savedBizRolePerms))}
                                className="px-3 py-2 rounded-xl border border-gray-300 dark:border-slate-600 bg-white dark:bg-slate-900 text-xs font-bold text-gray-700 dark:text-slate-200 hover:bg-gray-50 cursor-pointer disabled:opacity-50"
                              >
                                Discard
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={savingBizRole || dirtyBizRoleKeys.length === 0}
                              onClick={() => {
                                void handleSaveBizRolesChanges();
                              }}
                              className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shadow-sm"
                            >
                              <ButtonLoader busy={savingBizRole} busyText="Saving..." idleText="Save Changes" />
                            </button>
                          </div>
                        </div>

                        {/* Add Custom AI Disclosure Rule */}
                        <form
                          onSubmit={handleAddBizCustomRule}
                          className="rounded-xl border border-dashed border-indigo-300 dark:border-indigo-500/40 bg-indigo-50/30 dark:bg-slate-800/40 p-3.5 space-y-2.5"
                        >
                          <div className="text-xs font-extrabold text-indigo-950 dark:text-indigo-100">
                            + Add Custom Business Privacy / Disclosure Rule
                          </div>
                          <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                            <input
                              value={newRuleLabel}
                              onChange={(e) => setNewRuleLabel(e.target.value)}
                              placeholder="Rule topic (e.g. Head Office Address, Wholesale Margin)"
                              className="sm:col-span-4 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                            />
                            <input
                              value={newRuleDesc}
                              onChange={(e) => setNewRuleDesc(e.target.value)}
                              placeholder="Optional description of what this controls..."
                              className="sm:col-span-6 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                            />
                            <button
                              type="submit"
                              disabled={creatingRule || newRuleLabel.trim().length < 2}
                              className="sm:col-span-2 px-3 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                            >
                              <ButtonLoader busy={creatingRule} busyText="Adding..." idleText="Add Rule" />
                            </button>
                          </div>
                        </form>
                      </>
                    )}
                  </div>
                </div>
              );
            })()}

            {/* TAB 3: UNIFIED AI, CO-OWNERS & SENSITIVE VAULT */}
            {activeTab === "config" && (
              <div className="space-y-4">
                {/* Card 1: Unified AI Identity & Greetings (Open to Primary Owner + Co-Owners) */}
                <form
                  onSubmit={handleSaveBrandProfile}
                  className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4"
                >
                  <div>
                    <h2 className="text-sm font-extrabold">
                      {activeBiz.name} Chatbox Identity, Brand Tone &amp; Greetings
                    </h2>
                    <p className="text-xs text-gray-500 dark:text-slate-400">
                      Co-Owners can safely adjust Chatbox Display Name, brand tone, welcome greeting, and escalation numbers without needing the Security Vault Passcode. (Global AI Name &ldquo;{activeBiz.assistant_name || "Lina"}&rdquo; is managed platform-wide by Super Admin.)
                    </p>
                  </div>

                  {/* Business Chatbox Logo & Brand Monogram */}
                  <div className="rounded-xl border border-gray-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/40 p-3.5 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-12 h-12 rounded-xl bg-slate-900 text-white font-extrabold text-sm flex items-center justify-center overflow-hidden border border-slate-300 dark:border-slate-600 p-0.5 shrink-0">
                        {activeBiz.logo_url && !logoPreviewFailed ? (
                          <img
                            src={activeBiz.logo_url}
                            alt={activeBiz.name}
                            onError={() => setLogoPreviewFailed(true)}
                            className="w-full h-full object-contain rounded-lg"
                          />
                        ) : (
                          <span>{activeBiz.brand_initials || activeBiz.name.slice(0, 2).toUpperCase()}</span>
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="text-xs font-extrabold">
                          Chatbox Brand Logo ({activeBiz.logo_url ? "Custom Logo Active" : "Using Initials Fallback"})
                        </div>
                        <div className="text-[11px] text-gray-500 dark:text-slate-400">
                          Shown beside every AI reply in your chat widget (and across {activeBiz.name} stores). If empty, shows <span className="font-bold">{activeBiz.brand_initials || activeBiz.name.slice(0, 2).toUpperCase()}</span>.
                        </div>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {!hasBizFeature("feature_chatbox_branding") ? (
                        <span className="px-2.5 py-1 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/50 text-amber-900 dark:text-amber-200 text-[11px] font-bold">
                          Logo Branding requires higher plan
                        </span>
                      ) : (
                        <>
                          <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-bold cursor-pointer shadow-2xs">
                            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" />
                            </svg>
                            <input
                              type="file"
                              accept="image/*"
                              className="hidden"
                              disabled={uploadingLogo}
                              onChange={(e) => {
                                const f = e.target.files?.[0] || null;
                                e.target.value = "";
                                if (f) void handleUploadBusinessLogo(f);
                              }}
                            />
                            <ButtonLoader busy={uploadingLogo} busyText="Uploading..." idleText={activeBiz.logo_url ? "Change Logo" : "Upload Logo"} />
                          </label>
                          {activeBiz.logo_url && (
                            <button
                              type="button"
                              disabled={uploadingLogo}
                              onClick={() => {
                                setConfirmNotes("");
                                setConfirmState({
                                  title: `Remove ${activeBiz.name} Chatbox Logo?`,
                                  message: "Your chatbox will fall back to clean brand initials until you upload a new logo.",
                                  confirmLabel: "Yes, Remove Logo",
                                  tone: "rose",
                                  onConfirm: async () => handleRemoveBusinessLogo(),
                                });
                              }}
                              className="px-3 py-1.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-500/30 text-xs font-bold cursor-pointer disabled:opacity-50"
                            >
                              Remove
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    <div className="space-y-1.5">
                      <label className="block text-[11px] font-bold">Business Name</label>
                      <input
                        value={cfgName}
                        onChange={(e) => setCfgName(e.target.value)}
                        required
                        className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                      />
                      <button
                        type="button"
                        disabled={savingConfig || savingFieldKey === "name" || !cfgName.trim()}
                        onClick={() =>
                          void handlePatchSingleField(
                            "name",
                            { name: cfgName.trim() },
                            `Business Name updated to "${cfgName.trim()}".`
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                      >
                        <ButtonLoader busy={savingFieldKey === "name"} busyText="Saving..." idleText="Save Name" />
                      </button>
                    </div>
                    <div className="space-y-1.5">
                      <label className="block text-[11px] font-bold">
                        Chatbox Display Name {!hasBizFeature("feature_chatbox_branding") && <span className="text-amber-700">(Upgrade Plan)</span>}
                      </label>
                      <input
                        value={cfgChatboxName}
                        disabled={!hasBizFeature("feature_chatbox_branding")}
                        onChange={(e) => setCfgChatboxName(e.target.value)}
                        placeholder={activeBiz.effective_chatbox_display_name || `${activeBiz.name.split(/\s+/)[0]} Desk`}
                        className="w-full bg-sky-50/70 dark:bg-sky-950/30 border border-sky-300 dark:border-sky-500/40 rounded-xl px-3 py-2 text-xs font-bold disabled:opacity-50"
                      />
                      <button
                        type="button"
                        disabled={!hasBizFeature("feature_chatbox_branding") || savingConfig || savingFieldKey === "chatbox_display_name"}
                        onClick={() =>
                          void handlePatchSingleField(
                            "chatbox_display_name",
                            { chatbox_display_name: cfgChatboxName.trim() },
                            "Chatbox Display Name saved."
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                      >
                        <ButtonLoader busy={savingFieldKey === "chatbox_display_name"} busyText="Saving..." idleText="Save Display Name" />
                      </button>
                    </div>
                    <div className="space-y-1.5">
                      <label className="block text-[11px] font-bold">
                        Business Brand AI Tone {!hasBizFeature("feature_ai_tone_controls") && <span className="text-amber-700">(Upgrade Plan)</span>}
                      </label>
                      <select
                        value={cfgTone}
                        disabled={!hasBizFeature("feature_ai_tone_controls")}
                        onChange={(e) => setCfgTone(e.target.value)}
                        className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-semibold disabled:opacity-50"
                      >
                        <option value="formal">Formal / Corporate (Default SaaS)</option>
                        <option value="friendly_lagos">Warm &amp; Friendly</option>
                        <option value="concise">Short &amp; Concise</option>
                        <option value="luxury">Luxury Concierge</option>
                        <option value="informal">Casual &amp; Relaxed</option>
                        <option value="playful">Funny &amp; Playful</option>
                      </select>
                      <button
                        type="button"
                        disabled={!hasBizFeature("feature_ai_tone_controls") || savingConfig || savingFieldKey === "ai_tone"}
                        onClick={() =>
                          void handlePatchSingleField(
                            "ai_tone",
                            { ai_tone: cfgTone },
                            "Business Brand AI Tone updated."
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                      >
                        <ButtonLoader busy={savingFieldKey === "ai_tone"} busyText="Saving..." idleText="Save Tone" />
                      </button>
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-[11px] font-bold">Business Welcome Greeting</label>
                    <input
                      value={cfgWelcome}
                      onChange={(e) => setCfgWelcome(e.target.value)}
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                    />
                    <button
                      type="button"
                      disabled={savingConfig || savingFieldKey === "welcome_message"}
                      onClick={() =>
                        void handlePatchSingleField(
                          "welcome_message",
                          { welcome_message: cfgWelcome.trim() },
                          "Business Welcome Greeting saved."
                        )
                      }
                      className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={savingFieldKey === "welcome_message"} busyText="Saving..." idleText="Save Greeting" />
                    </button>
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-[11px] font-bold">
                      Business Overview, Plans &amp; Onboarding Context
                    </label>
                    <textarea
                      rows={3}
                      value={cfgSummary}
                      onChange={(e) => setCfgSummary(e.target.value)}
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                    />
                    <button
                      type="button"
                      disabled={savingConfig || savingFieldKey === "business_summary"}
                      onClick={() =>
                        void handlePatchSingleField(
                          "business_summary",
                          { business_summary: cfgSummary.trim() },
                          "Business Overview & Context saved."
                        )
                      }
                      className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={savingFieldKey === "business_summary"} busyText="Saving..." idleText="Save Overview" />
                    </button>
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
                    <div className="mt-2">
                      <button
                        type="button"
                        disabled={savingConfig || savingFieldKey === "escalation_phone"}
                        onClick={() =>
                          void handlePatchSingleField(
                            "escalation_phone",
                            { escalation_phone: cfgEscalations.map((s) => s.trim()).filter(Boolean).slice(0, 5).join(", ") },
                            "Business Escalation Phones saved."
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 text-sky-700 dark:text-sky-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                      >
                        <ButtonLoader busy={savingFieldKey === "escalation_phone"} busyText="Saving..." idleText="Save Escalation Phones" />
                      </button>
                    </div>
                  </div>

                  <div className="pt-2 border-t border-gray-100 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] text-gray-500 dark:text-slate-400">
                      Save any single field right under it, or save all modified identity fields together:
                    </span>
                    <button
                      type="submit"
                      disabled={savingConfig || Boolean(savingFieldKey)}
                      className="px-5 py-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                    >
                      <ButtonLoader
                        busy={savingConfig}
                        busyText="Saving Profile..."
                        idleText="Save All Brand & AI Settings"
                      />
                    </button>
                  </div>
                </form>

                {/* Card 2: Business Co-Owners (Primary Owner Adds/Removes Partners) */}
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-sm font-extrabold">Business Owners &amp; Co-Owners ({coOwners.length})</h3>
                        <SectionSyncBadge busy={loadingCoOwners} label="Loading..." />
                        {!hasBizFeature("feature_business_co_owners") && (
                          <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 text-[10px] font-black uppercase">
                            Upgrade Plan
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-gray-500 dark:text-slate-400">
                        {!hasBizFeature("feature_business_co_owners")
                          ? `Adding Business Co-Owners is included on higher WhatsFlow plans (${activeBiz.subscription_plan_name || "Current Plan"} supports Primary Owner only).`
                          : activeBiz.is_primary_owner
                          ? "As Primary Owner, you can add or remove partners/co-owners anytime. Share the Security Vault Passcode separately only with co-owners who should edit APIs."
                          : "Only the Primary Business Owner can add or remove Co-Owners."}
                      </p>
                    </div>
                  </div>

                  {!hasBizFeature("feature_business_co_owners") ? (
                    <div className="rounded-xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/60 dark:bg-amber-950/20 p-3 text-xs font-semibold text-amber-900 dark:text-amber-200">
                      Upgrade your Business subscription plan via Super Admin to invite additional Co-Owners.
                    </div>
                  ) : (
                    <>
                      <div className="grid sm:grid-cols-2 gap-2">
                        {coOwners.map((co) => (
                          <div
                            key={co.user_id}
                            className="flex items-center justify-between gap-2 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/60 px-3 py-2 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="font-extrabold flex items-center gap-1.5 flex-wrap">
                                <span className="truncate">{co.full_name || co.email}</span>
                                {co.is_primary ? (
                                  <span className="px-2 py-0.5 rounded-full text-[10px] font-black uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                                    Primary Owner
                                  </span>
                                ) : (
                                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-200">
                                    Co-Owner
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-gray-500 truncate">{co.email}</div>
                            </div>
                            {activeBiz.is_primary_owner && !co.is_primary && (
                              <button
                                type="button"
                                onClick={() => {
                                  setConfirmNotes("");
                                  setConfirmState({
                                    title: `Remove Co-Owner "${co.full_name || co.email}"?`,
                                    message: `Revoke Co-Owner access for ${co.email} from ${activeBiz.name}?`,
                                    confirmLabel: "Yes, Remove",
                                    tone: "rose",
                                    onConfirm: async () => handleRemoveCoOwner(co.user_id),
                                  });
                                }}
                                className="px-2.5 py-1 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-[11px] font-bold cursor-pointer shrink-0"
                              >
                                Remove
                              </button>
                            )}
                          </div>
                        ))}
                      </div>

                      {activeBiz.is_primary_owner && (
                        <form onSubmit={handleAddCoOwner} className="grid sm:grid-cols-12 gap-2 pt-1">
                          <input
                            type="email"
                            required
                            value={coOwnerEmail}
                            onChange={(e) => setCoOwnerEmail(e.target.value)}
                            placeholder="Partner / Co-Owner email *"
                            className="sm:col-span-5 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                          />
                          <input
                            value={coOwnerName}
                            onChange={(e) => setCoOwnerName(e.target.value)}
                            placeholder="Full name (if new account)"
                            className="sm:col-span-4 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                          />
                          <button
                            type="submit"
                            disabled={addingCoOwner}
                            className="sm:col-span-3 px-3 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                          >
                            <ButtonLoader busy={addingCoOwner} busyText="Adding..." idleText="+ Add Co-Owner" />
                          </button>
                        </form>
                      )}
                    </>
                  )}
                </div>

                {/* Card 3: Sensitive APIs, Secrets & Webhooks Vault (Passcode Locked) */}
                <div className="bg-white dark:bg-slate-900 rounded-2xl border-2 border-amber-300/80 dark:border-amber-500/40 p-4 sm:p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-sm font-extrabold">
                          Sensitive APIs, Secrets &amp; Webhooks Vault
                        </h3>
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase ${
                            unlockedVaultPin
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {unlockedVaultPin ? "Unlocked" : activeBiz.has_vault_pin ? "Locked" : "Setup Required"}
                        </span>
                      </div>
                      <p className="text-xs text-gray-500 dark:text-slate-400">
                        AI Brain (Live Knowledge Hook URL, PDFs, Website Crawl &amp; FAQs), Meta WhatsApp Phone ID, Sync URLs, Outbound Webhook Secrets, Website Widget switch, and Secret Rotation are strictly locked here.
                      </p>
                    </div>
                    {unlockedVaultPin && (
                      <button
                        type="button"
                        onClick={() => {
                          setUnlockedVaultPin("");
                          setVaultKnowledgeSources([]);
                          setVaultKnowledgeLoaded(false);
                          setCfgKnowledgeHookUrl("");
                          setHookTestPreview(null);
                        }}
                        className="px-3 py-1.5 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
                      >
                        Lock Vault
                      </button>
                    )}
                  </div>

                  {!hasBizFeature("feature_business_vault") ? (
                    <div className="rounded-xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/60 dark:bg-amber-950/20 p-3 text-xs font-semibold text-amber-900 dark:text-amber-200">
                      Security Vault Passcode protection, API Secret Rotation &amp; Webhooks are included on higher WhatsFlow plans ({activeBiz.subscription_plan_name || "Current Plan"}).
                    </div>
                  ) : null}

                  {hasBizFeature("feature_business_vault") && !activeBiz.has_vault_pin && !unlockedVaultPin ? (
                    activeBiz.is_primary_owner ? (
                      <form onSubmit={handleSetupVaultPin} autoComplete="off" className="rounded-xl bg-amber-50/70 dark:bg-amber-950/20 border border-amber-200 dark:border-amber-500/30 p-4 space-y-3">
                        <div className="text-xs font-extrabold text-amber-950 dark:text-amber-100">
                          First-Time Primary Owner Setup: Create Your Security Vault Passcode
                        </div>
                        <p className="text-[11px] text-amber-900/80 dark:text-amber-200/80">
                          Set a passcode (minimum 4 characters) to protect your Meta WhatsApp IDs, Sync URLs, Webhooks, Widget control, and Sync Secrets. Only you (or Super Admin upon reset request) control this passcode.
                        </p>
                        <div className="grid sm:grid-cols-2 gap-2.5">
                          <PasswordInput
                            preventAutofill
                            name="vault_setup_pin"
                            required
                            minLength={4}
                            value={setupPin}
                            onChange={(e) => setSetupPin(e.target.value)}
                            placeholder="Create Vault Passcode *"
                            className="w-full bg-white dark:bg-slate-900 border border-amber-300 dark:border-amber-500/40 rounded-xl px-3 py-2 text-xs"
                          />
                          <PasswordInput
                            preventAutofill
                            name="vault_setup_confirm_pin"
                            required
                            minLength={4}
                            value={setupConfirmPin}
                            onChange={(e) => setSetupConfirmPin(e.target.value)}
                            placeholder="Confirm Vault Passcode *"
                            className="w-full bg-white dark:bg-slate-900 border border-amber-300 dark:border-amber-500/40 rounded-xl px-3 py-2 text-xs"
                          />
                        </div>
                        <button
                          type="submit"
                          disabled={vaultBusy}
                          className="px-4 py-2 rounded-xl bg-amber-600 hover:bg-amber-700 text-white text-xs font-extrabold cursor-pointer"
                        >
                          <ButtonLoader busy={vaultBusy} busyText="Saving Passcode..." idleText="Create Security Vault Passcode" />
                        </button>
                      </form>
                    ) : (
                      <div className="rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-gray-200 dark:border-slate-700 p-4 text-xs text-gray-600 dark:text-slate-300">
                        Sensitive APIs &amp; Secrets are locked until the Primary Business Owner ({activeBiz.primary_owner_name || activeBiz.primary_owner_email || "Founder"}) sets up the Security Vault Passcode.
                      </div>
                    )
                  ) : !unlockedVaultPin ? (
                    <form onSubmit={handleVerifyVaultPin} autoComplete="off" className="rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-gray-200 dark:border-slate-700 p-4 space-y-3">
                      <div className="text-xs font-bold">
                        Enter Security Vault Passcode to view or modify API URLs, Meta Phone ID, Webhooks, Widget, or Sync Secrets:
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <PasswordInput
                          preventAutofill
                          name="vault_unlock_passcode"
                          wrapperClassName="flex-1 min-w-[200px]"
                          required
                          value={vaultPinInput}
                          onChange={(e) => setVaultPinInput(e.target.value)}
                          placeholder="Enter Security Vault Passcode..."
                          className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                        />
                        <button
                          type="submit"
                          disabled={vaultBusy}
                          className="px-4 py-2 rounded-xl bg-amber-600 hover:bg-amber-700 text-white text-xs font-extrabold cursor-pointer"
                        >
                          <ButtonLoader busy={vaultBusy} busyText="Verifying..." idleText="Unlock Vault" />
                        </button>
                        <button
                          type="button"
                          disabled={vaultBusy || activeBiz.vault_reset_requested}
                          onClick={() => {
                            setConfirmNotes("");
                            setConfirmState({
                              title: "Request Security Vault Passcode Reset?",
                              message: `Notify Super Admin to generate a new Security Vault Passcode and email it strictly to the Primary Owner's email (${activeBiz.primary_owner_email || "primary owner email"})?`,
                              confirmLabel: "Request Passcode Reset",
                              tone: "amber",
                              onConfirm: async () => handleRequestVaultReset(),
                            });
                          }}
                          className="px-3 py-2 rounded-xl bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-xs font-bold cursor-pointer disabled:opacity-50"
                        >
                          {activeBiz.vault_reset_requested ? "Reset Requested" : "Forgot Passcode?"}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="space-y-4">
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">Partner Base API URL</label>
                          <input
                            value={cfgApiBase}
                            onChange={(e) => setCfgApiBase(e.target.value)}
                            placeholder="https://yourplatform.com"
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "api_base_url"}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Partner Base API URL for ${activeBiz.name}?`,
                                message: `Update Partner Base API URL to "${cfgApiBase.trim() || "(empty)"}"?`,
                                confirmLabel: "Save Base URL",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "api_base_url",
                                    { api_base_url: cfgApiBase.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Partner Base API URL saved."
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "api_base_url"} busyText="Saving..." idleText="Save Base URL" />
                          </button>
                        </div>
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">Store Sync Pull URL</label>
                          <input
                            value={cfgTenantsUrl}
                            onChange={(e) => setCfgTenantsUrl(e.target.value)}
                            placeholder="https://.../internal-tenants"
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "tenants_sync_url"}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Store Sync Pull URL for ${activeBiz.name}?`,
                                message: `Update Store Sync Pull URL to "${cfgTenantsUrl.trim() || "(empty)"}"?`,
                                confirmLabel: "Save Sync URL",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "tenants_sync_url",
                                    { tenants_sync_url: cfgTenantsUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Store Sync Pull URL saved."
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "tenants_sync_url"} busyText="Saving..." idleText="Save Sync URL" />
                          </button>
                        </div>
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">Public Directory URL (Optional)</label>
                          <input
                            value={cfgDirUrl}
                            onChange={(e) => setCfgDirUrl(e.target.value)}
                            placeholder="https://.../public-directory"
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "public_directory_url"}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Public Directory URL for ${activeBiz.name}?`,
                                message: `Update Public Directory URL to "${cfgDirUrl.trim() || "(empty)"}"?`,
                                confirmLabel: "Save Directory URL",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "public_directory_url",
                                    { public_directory_url: cfgDirUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Public Directory URL saved."
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "public_directory_url"} busyText="Saving..." idleText="Save Directory URL" />
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-gray-100 dark:border-slate-800">
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">
                            Meta WhatsApp Phone Number ID ({activeBiz.has_whatsapp_phone ? "Connected" : "Optional"})
                          </label>
                          <input
                            value={cfgPhoneId}
                            onChange={(e) => setCfgPhoneId(e.target.value)}
                            placeholder="Leave blank to keep existing"
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "whatsapp_phone_id" || !cfgPhoneId.trim()}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Meta WhatsApp Phone ID for ${activeBiz.name}?`,
                                message: "This updates the live Meta Cloud API Phone Number ID used for incoming/outgoing WhatsApp routing.",
                                confirmLabel: "Save Phone ID",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "whatsapp_phone_id",
                                    { whatsapp_phone_id: cfgPhoneId.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Meta WhatsApp Phone Number ID saved.",
                                    ["phoneId"]
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "whatsapp_phone_id"} busyText="Saving..." idleText="Save Phone ID" />
                          </button>
                        </div>
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">
                            Shared AI WhatsApp Display Number
                          </label>
                          <PhoneInput
                            value={cfgDisplayNumber}
                            onChange={(val) => setCfgDisplayNumber(val)}
                            placeholder="8012345678"
                            inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                            selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "whatsapp_display_number"}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Shared AI WhatsApp Number for ${activeBiz.name}?`,
                                message: `Update the public Chat on WhatsApp display number to "${cfgDisplayNumber.trim() || "(empty)"}"?`,
                                confirmLabel: "Save Display Number",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "whatsapp_display_number",
                                    { whatsapp_display_number: cfgDisplayNumber.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Shared AI WhatsApp Display Number saved."
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "whatsapp_display_number"} busyText="Saving..." idleText="Save WhatsApp Number" />
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-gray-100 dark:border-slate-800">
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">Outbound Actions Webhook URL</label>
                          <input
                            type="url"
                            value={cfgWebhookUrl}
                            onChange={(e) => setCfgWebhookUrl(e.target.value)}
                            placeholder="https://api.yourapp.com/webhooks/whatsflow"
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "webhook_url"}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Outbound Webhook URL for ${activeBiz.name}?`,
                                message: `Update Outbound Actions Webhook URL to "${cfgWebhookUrl.trim() || "(empty)"}"?`,
                                confirmLabel: "Save Webhook URL",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "webhook_url",
                                    { webhook_url: cfgWebhookUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Outbound Actions Webhook URL saved."
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "webhook_url"} busyText="Saving..." idleText="Save Webhook URL" />
                          </button>
                        </div>
                        <div className="space-y-1.5">
                          <label className="block text-[11px] font-bold">Webhook Signing Secret</label>
                          <PasswordInput
                            preventAutofill
                            name="biz_webhook_signing_secret"
                            value={cfgWebhookSecret}
                            onChange={(e) => setCfgWebhookSecret(e.target.value)}
                            placeholder={activeBiz.has_webhook_secret ? "Saved (leave blank to keep)" : "Optional HMAC secret"}
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingConfig || savingFieldKey === "webhook_secret" || !cfgWebhookSecret.trim()}
                            onClick={() => {
                              setConfirmNotes("");
                              setConfirmState({
                                title: `Save Webhook Signing Secret for ${activeBiz.name}?`,
                                message: "This rotates the HMAC signing secret sent on outbound webhook requests.",
                                confirmLabel: "Save Signing Secret",
                                tone: "indigo",
                                onConfirm: async () =>
                                  handlePatchSingleField(
                                    "webhook_secret",
                                    { webhook_secret: cfgWebhookSecret.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Webhook Signing Secret saved.",
                                    ["webhookSecret"]
                                  ),
                              });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingFieldKey === "webhook_secret"} busyText="Saving..." idleText="Save Signing Secret" />
                          </button>
                        </div>
                      </div>

                      <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/30 bg-emerald-50/40 dark:bg-slate-800/50 p-4 space-y-4">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <h4 className="text-xs font-extrabold uppercase tracking-wide text-emerald-900 dark:text-emerald-200">
                              AI Brain &amp; Public Knowledge Base (Live Hook OR PDF / FAQ)
                            </h4>
                            <p className="text-[11px] text-gray-600 dark:text-slate-300 mt-0.5">
                              Plug a live non-sensitive Public Knowledge API Hook URL from your app, upload a Public Knowledge PDF, crawl public pages, or paste FAQs so {activeBiz.assistant_name || "Lina"} answers plans, links, hardware, and onboarding accurately.
                            </p>
                          </div>
                          <SectionSyncBadge busy={loadingVaultKnowledge} label="Loading AI Brain..." />
                        </div>

                        <div className="space-y-2">
                          <label className="block text-[11px] font-bold">
                            Live Public Knowledge API Hook URL (Optional, Recommended)
                          </label>
                          <div className="flex flex-wrap gap-2">
                            <input
                              type="url"
                              value={cfgKnowledgeHookUrl}
                              onChange={(e) => setCfgKnowledgeHookUrl(e.target.value)}
                              placeholder="https://yourapp.com/api/v1/whatsflow-widget/public-knowledge"
                              className="flex-1 min-w-[220px] bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                            />
                            <button
                              type="button"
                              disabled={testingHook || !cfgKnowledgeHookUrl.trim()}
                              onClick={() => void handleTestKnowledgeHook()}
                              className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                            >
                              <ButtonLoader busy={testingHook} busyText="Testing..." idleText="Test Hook" />
                            </button>
                            <button
                              type="button"
                              disabled={savingConfig || savingFieldKey === "public_knowledge_api_url"}
                              onClick={() => {
                                setConfirmNotes("");
                                setConfirmState({
                                  title: `Save Public Knowledge Hook URL for ${activeBiz.name}?`,
                                  message: cfgKnowledgeHookUrl.trim()
                                    ? `Connect Live Public Knowledge API Hook URL "${cfgKnowledgeHookUrl.trim()}" to ${activeBiz.name}'s AI Brain?`
                                    : `Clear the Live Public Knowledge API Hook URL for ${activeBiz.name}?`,
                                  confirmLabel: "Save Hook URL",
                                  tone: "emerald",
                                  onConfirm: async () =>
                                    handlePatchSingleField(
                                      "public_knowledge_api_url",
                                      { public_knowledge_api_url: cfgKnowledgeHookUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                      "Live Public Knowledge Hook URL saved."
                                    ),
                                });
                              }}
                              className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                            >
                              <ButtonLoader busy={savingFieldKey === "public_knowledge_api_url"} busyText="Saving..." idleText="Save Hook URL" />
                            </button>
                          </div>
                          {hookTestPreview?.ok && (
                            <div className="rounded-xl bg-white dark:bg-slate-900 border border-emerald-300 dark:border-emerald-700 p-2.5 text-[11px] space-y-1">
                              <div className="font-bold text-emerald-700 dark:text-emerald-300">
                                Hook Verified{hookTestPreview.sections?.length ? ` (${hookTestPreview.sections.join(", ")})` : ""}
                              </div>
                              {hookTestPreview.preview && (
                                <pre className="text-[10px] font-mono text-gray-600 dark:text-slate-300 whitespace-pre-wrap break-all max-h-24 overflow-y-auto">
                                  {hookTestPreview.preview}...
                                </pre>
                              )}
                            </div>
                          )}
                        </div>

                        <div className="space-y-3 pt-2 border-t border-emerald-200/70 dark:border-slate-700">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              <div className="text-[11px] font-extrabold uppercase tracking-wide text-indigo-900 dark:text-indigo-200">
                                Role-Based In-App Copilot Hooks ({appModulesCount} Modules Synced)
                              </div>
                              <p className="text-[11px] text-gray-600 dark:text-slate-300 mt-0.5">
                                Optional: connect your app&apos;s Internal Module Guide API and Live Role Query API so AI-plan users &amp; admins get role-gated page explanations and live records inside the widget.
                              </p>
                            </div>
                          </div>
                          <div className="space-y-2">
                            <label className="block text-[11px] font-bold">
                              Internal App Manual Hook URL
                            </label>
                            <div className="flex flex-wrap gap-2">
                              <input
                                type="url"
                                value={cfgCopilotKnowledgeUrl}
                                onChange={(e) => setCfgCopilotKnowledgeUrl(e.target.value)}
                                placeholder="https://yourapp.com/api/whatsflow-widget/internal-knowledge"
                                className="flex-1 min-w-[220px] bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                              />
                              <button
                                type="button"
                                disabled={savingConfig || savingFieldKey === "copilot_knowledge_url"}
                                onClick={() =>
                                  void handlePatchSingleField(
                                    "copilot_knowledge_url",
                                    { copilot_knowledge_url: cfgCopilotKnowledgeUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Internal App Manual Hook URL saved."
                                  )
                                }
                                className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                              >
                                <ButtonLoader busy={savingFieldKey === "copilot_knowledge_url"} busyText="Saving..." idleText="Save Manual URL" />
                              </button>
                              <button
                                type="button"
                                disabled={syncingAppModules || !cfgCopilotKnowledgeUrl.trim()}
                                onClick={async () => {
                                  if (!activeBiz) return;
                                  setSyncingAppModules(true);
                                  setErrorMsg("");
                                  setNotice("");
                                  try {
                                    const res = await apiFetch(
                                      `/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/copilot/sync-modules`,
                                      {
                                        method: "POST",
                                        headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ url: cfgCopilotKnowledgeUrl.trim(), vault_pin: unlockedVaultPin || undefined }),
                                      }
                                    );
                                    const d = await res.json();
                                    if (!res.ok) throw new Error(d.detail || "Failed syncing app modules.");
                                    setAppModulesCount(Number(d.modules_synced || 0));
                                    setNotice(`Synced ${d.modules_synced || 0} role-tagged app module guides for ${activeBiz.name}.`);
                                  } catch (err) {
                                    setErrorMsg(err instanceof Error ? err.message : "Module sync failed.");
                                  } finally {
                                    setSyncingAppModules(false);
                                  }
                                }}
                                className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                              >
                                <ButtonLoader busy={syncingAppModules} busyText="Syncing..." idleText="Sync App Modules" />
                              </button>
                            </div>
                          </div>
                          <div className="space-y-2">
                            <label className="block text-[11px] font-bold">
                              Live Role-Gated Copilot Query Hook URL
                            </label>
                            <div className="flex flex-wrap gap-2">
                              <input
                                type="url"
                                value={cfgCopilotQueryUrl}
                                onChange={(e) => setCfgCopilotQueryUrl(e.target.value)}
                                placeholder="https://yourapp.com/api/whatsflow-widget/copilot-query"
                                className="flex-1 min-w-[220px] bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                              />
                              <button
                                type="button"
                                disabled={savingConfig || savingFieldKey === "copilot_query_url"}
                                onClick={() =>
                                  void handlePatchSingleField(
                                    "copilot_query_url",
                                    { copilot_query_url: cfgCopilotQueryUrl.trim(), vault_pin: unlockedVaultPin || undefined },
                                    "Live Copilot Query Hook URL saved."
                                  )
                                }
                                className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                              >
                                <ButtonLoader busy={savingFieldKey === "copilot_query_url"} busyText="Saving..." idleText="Save Query URL" />
                              </button>
                            </div>
                          </div>
                        </div>

                        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 pt-2 border-t border-emerald-200/70 dark:border-slate-700">
                          <form onSubmit={handleUploadVaultPdf} className="rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 p-3.5 space-y-3 flex flex-col justify-between">
                            <div className="space-y-2">
                              <div>
                                <div className="text-[11px] font-extrabold uppercase tracking-wide">
                                  Upload Public Knowledge PDF
                                </div>
                                <p className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5">
                                  Attach public plans, hardware specs, or onboarding PDFs for AI retrieval.
                                </p>
                              </div>
                              <FileUploadDropzone
                                kind="pdf"
                                accept=".pdf"
                                file={vaultPdfFile}
                                onFileSelect={setVaultPdfFile}
                                disabled={uploadingVaultPdf}
                                title="Click to choose PDF or drag & drop here"
                                subtitle="Accepted: .pdf public knowledge guide"
                              />
                            </div>
                            <div className="flex justify-end">
                              <button
                                type="submit"
                                disabled={uploadingVaultPdf || !vaultPdfFile}
                                className="px-4 py-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                              >
                                <ButtonLoader busy={uploadingVaultPdf} busyText="Uploading..." idleText="Upload & Index PDF" />
                              </button>
                            </div>
                          </form>

                          <form onSubmit={handleImportVaultUrl} className="rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 p-3 space-y-2">
                            <div className="text-[11px] font-extrabold uppercase tracking-wide">
                              Import Public Website URL
                            </div>
                            <div className="flex gap-2">
                              <input
                                type="url"
                                value={vaultWebUrl}
                                onChange={(e) => setVaultWebUrl(e.target.value)}
                                placeholder="https://yourapp.com"
                                className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs"
                              />
                              <button
                                type="submit"
                                disabled={importingVaultUrl || !vaultWebUrl.trim()}
                                className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                              >
                                <ButtonLoader busy={importingVaultUrl} busyText="Scanning..." idleText="Import URL" />
                              </button>
                            </div>
                            <label className="inline-flex items-center gap-1.5 text-[11px] text-gray-500 dark:text-slate-400 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={vaultWebFollow}
                                onChange={(e) => setVaultWebFollow(e.target.checked)}
                                className="rounded text-indigo-600"
                              />
                              <span>Scan Pricing / About / FAQ subpages</span>
                            </label>
                          </form>
                        </div>

                        <form onSubmit={handleUploadVaultFaq} className="rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 p-3 space-y-2">
                          <div className="text-[11px] font-extrabold uppercase tracking-wide">
                            Add Knowledge Text / FAQ
                          </div>
                          <div className="grid sm:grid-cols-3 gap-2">
                            <input
                              value={vaultFaqFilename}
                              onChange={(e) => setVaultFaqFilename(e.target.value)}
                              placeholder="Source Name (e.g. pricing.txt, platform_faq.txt)"
                              className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                            />
                            <div className="sm:col-span-2 text-[11px] text-gray-500 dark:text-slate-400 flex items-center">
                              Use separate Source Names for Pricing Plans, Founder Bio, Hardware, or Policies.
                            </div>
                          </div>
                          <textarea
                            rows={4}
                            value={vaultFaqText}
                            onChange={(e) => setVaultFaqText(e.target.value)}
                            placeholder="Paste official links, pricing tiers, founder details, POS hardware, or onboarding policies..."
                            className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                          />
                          <button
                            type="submit"
                            disabled={savingVaultFaq || vaultFaqText.trim().length < 10}
                            className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                          >
                            <ButtonLoader busy={savingVaultFaq} busyText="Indexing..." idleText="Save & Index FAQ" />
                          </button>
                        </form>

                        <div className="space-y-2">
                          <div className="text-[11px] font-extrabold uppercase tracking-wide">
                            Indexed AI Brain Sources ({vaultKnowledgeSources.length})
                          </div>
                          {loadingVaultKnowledge && vaultKnowledgeSources.length === 0 ? (
                            <CardGridSkeleton count={2} label="Loading indexed sources..." />
                          ) : vaultKnowledgeSources.length === 0 ? (
                            <div className="text-xs text-gray-500 dark:text-slate-400">
                              No PDF or text knowledge sources indexed yet. Plug a Live Hook URL or upload a PDF above.
                            </div>
                          ) : (
                            <div className="grid sm:grid-cols-2 gap-2">
                              {vaultKnowledgeSources.map((src) => (
                                <div
                                  key={src.filename}
                                  className="rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 p-2.5 flex items-start justify-between gap-2"
                                >
                                  <div className="min-w-0">
                                    <div className="text-xs font-bold truncate">{src.filename}</div>
                                    <div className="text-[11px] text-gray-500 dark:text-slate-400 line-clamp-2">
                                      {src.preview}...
                                    </div>
                                    <div className="text-[10px] text-emerald-700 dark:text-emerald-300 font-semibold mt-0.5">
                                      {src.chunk_count} chunk(s)
                                    </div>
                                  </div>
                                  <button
                                    type="button"
                                    disabled={deletingKnowledgeName === src.filename}
                                    onClick={() => {
                                      setConfirmNotes("");
                                      setConfirmState({
                                        title: `Remove "${src.filename}"?`,
                                        message: `Delete "${src.filename}" from ${activeBiz.name}'s AI Brain?`,
                                        confirmLabel: "Yes, Remove",
                                        tone: "rose",
                                        onConfirm: async () => handleDeleteVaultSource(src.filename),
                                      });
                                    }}
                                    className="px-2 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[11px] font-bold cursor-pointer shrink-0 disabled:opacity-50"
                                  >
                                    <ButtonLoader
                                      busy={deletingKnowledgeName === src.filename}
                                      busyText="Removing..."
                                      idleText="Remove"
                                    />
                                  </button>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Public Website Widget Maintenance Switch */}
                      <div className="rounded-xl border border-sky-200 dark:border-sky-500/30 bg-sky-50/50 dark:bg-slate-800/40 p-3.5 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-extrabold">Business Website Chatbox Widget</span>
                              {!hasBizFeature("feature_web_chatbox") ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-black uppercase bg-amber-100 text-amber-900">
                                  Upgrade Plan
                                </span>
                              ) : (
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                                    activeBiz.widget_enabled !== false
                                      ? "bg-emerald-100 text-emerald-800"
                                      : "bg-rose-100 text-rose-800"
                                  }`}
                                >
                                  {activeBiz.widget_enabled !== false ? "Active & Visible" : "Hidden / Maintenance"}
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-gray-500 dark:text-slate-400">
                              {!hasBizFeature("feature_web_chatbox")
                                ? "Embeddable Website Chatbox Widget requires a WhatsFlow plan with Web Chatbox enabled."
                                : `Disable anytime during maintenance to hide the chat widget on ${activeBiz.name}'s site; enable again when ready.`}
                            </div>
                          </div>
                          {hasBizFeature("feature_web_chatbox") && (
                            <button
                              type="button"
                              disabled={togglingWidget}
                            onClick={() => {
                              const currentlyEnabled = activeBiz.widget_enabled !== false;
                              setConfirmNotes("");
                              setConfirmState({
                                title: currentlyEnabled
                                  ? `Disable Website Widget for ${activeBiz.name}?`
                                  : `Enable Website Widget for ${activeBiz.name}?`,
                                message: currentlyEnabled
                                  ? "This immediately hides the website AI chatbox and pauses widget AI replies for maintenance."
                                  : "Make the website AI chatbox live and visible on your platform again?",
                                confirmLabel: currentlyEnabled ? "Yes, Disable & Hide Widget" : "Yes, Enable Widget",
                                tone: currentlyEnabled ? "rose" : "emerald",
                                onConfirm: async () => executeToggleBusinessWidget(!currentlyEnabled),
                              });
                            }}
                            className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                              activeBiz.widget_enabled !== false
                                ? "bg-rose-50 text-rose-700 border border-rose-200"
                                : "bg-sky-600 text-white"
                            }`}
                          >
                            <ButtonLoader
                              busy={togglingWidget}
                              busyText="Updating..."
                              idleText={activeBiz.widget_enabled !== false ? "Disable Widget" : "Enable Widget"}
                            />
                          </button>
                          )}
                        </div>
                        {hasBizFeature("feature_web_chatbox") && activeBiz.widget_key && activeBiz.widget_enabled !== false && (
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
                          type="button"
                          disabled={savingConfig || Boolean(savingFieldKey)}
                          onClick={() => {
                            setConfirmNotes("");
                            setConfirmState({
                              title: `Save All Sensitive API & Webhook Settings for ${activeBiz.name}?`,
                              message: "Applying changes to Meta WhatsApp IDs, Sync URLs, Knowledge Hook, or Outbound Webhooks affects live routing and data sync.",
                              confirmLabel: "Yes, Save All Sensitive Settings",
                              tone: "indigo",
                              onConfirm: async () => handleSaveVaultSettings(),
                            });
                          }}
                          className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                        >
                          <ButtonLoader
                            busy={savingConfig}
                            busyText="Saving All Vault Settings..."
                            idleText="Save All Sensitive API & Webhook Settings"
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
                                    body: JSON.stringify({ rotate_secret: true, vault_pin: unlockedVaultPin || undefined }),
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
                    </div>
                  )}
                </div>

                <AutomationControlsCard
                  settingsUrl={`/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/automation-settings`}
                  digestNowUrl={`/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/digest/send-now`}
                  title={`${activeBiz.name} Smart Automations, Digest & Chatbox Color`}
                  subtitle="Configure automated daily/weekly WhatsApp owner digests, missed-demand tracking, unpaid order reminders, and website chatbox accent color for your business."
                  enabledFeatures={activeBiz.enabled_features}
                />
              </div>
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
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={!hasBizFeature("feature_data_exports") || helpRequests.length === 0}
                      title={!hasBizFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to export tickets" : undefined}
                      onClick={() =>
                        setExportDataset({
                          title: `${activeBiz.name} Support Tickets`,
                          filenameBase: `whatsflow_${activeBiz.slug}_support_tickets`,
                          sheetName: "Support Tickets",
                          rows: helpRequests,
                          columns: [
                            { header: "ID", accessor: (hr: BusinessHelpRequest) => `#${hr.id}`, width: 6 },
                            { header: "Store Name", accessor: (hr: BusinessHelpRequest) => hr.business_name, width: 18 },
                            { header: "Store Code", accessor: (hr: BusinessHelpRequest) => (hr.store_code ? `#${hr.store_code}` : ""), width: 14 },
                            { header: "Requester", accessor: (hr: BusinessHelpRequest) => hr.requester_name || "", width: 16 },
                            { header: "Email", accessor: (hr: BusinessHelpRequest) => hr.requester_email, width: 22 },
                            { header: "Topic", accessor: (hr: BusinessHelpRequest) => hr.topic, width: 14 },
                            { header: "Message", accessor: (hr: BusinessHelpRequest) => hr.message, width: 32 },
                            { header: "Status", accessor: (hr: BusinessHelpRequest) => hr.status, width: 12 },
                            { header: "Escalated", accessor: (hr: BusinessHelpRequest) => hr.escalated_to_super_admin, width: 10 },
                            { header: "Created At", accessor: (hr: BusinessHelpRequest) => (hr.created_at ? new Date(hr.created_at).toLocaleString() : ""), width: 18 },
                          ],
                        })
                      }
                      className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40"
                    >
                      {hasBizFeature("feature_data_exports") ? "Export Tickets" : "Export (Upgrade Plan)"}
                    </button>
                    <button
                      type="button"
                      disabled={!hasBizFeature("feature_business_support")}
                      title={!hasBizFeature("feature_business_support") ? "Direct Super Admin escalation requires a higher plan" : undefined}
                      onClick={() => setShowEscalateModal(true)}
                      className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                    >
                      {hasBizFeature("feature_business_support") ? "Escalate Issue to Super Admin" : "Super Admin Escalation (Upgrade Plan)"}
                    </button>
                  </div>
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
                          {!hr.escalated_to_super_admin && hasBizFeature("feature_business_support") && (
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

            {activeTab === "messages" && (
              hasBizFeature("feature_message_logs") ? (
                <MessageLogPanel
                  listUrl={`/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/message-logs`}
                  deleteUrl={`/api/v1/business-portal/businesses/${encodeURIComponent(activeBiz.slug)}/message-logs/delete`}
                  title={`${activeBiz.name} Message Log`}
                  subtitle={`Inquiries and messages sent to ${activeBiz.name} via WhatsApp and Web Chatbox.`}
                  canExport={hasBizFeature("feature_data_exports")}
                />
              ) : (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-amber-200 dark:border-amber-800/50 p-6 text-center space-y-2">
                  <div className="text-sm font-extrabold text-amber-900 dark:text-amber-200">
                    Message Log Requires Plan Upgrade
                  </div>
                  <p className="text-xs text-gray-600 dark:text-slate-300 max-w-md mx-auto">
                    Your current plan ({activeBiz.subscription_plan_name || "Current Plan"}) does not include the full Message Log &amp; Audit History. Contact Super Admin to upgrade your Business plan.
                  </p>
                </div>
              )
            )}
          </>
        )}
        <footer className="pt-4 pb-2 text-center text-[11px] text-gray-500 dark:text-slate-400">
          WhatsFlow AI &middot; Developed by{" "}
          <span className="font-bold text-gray-700 dark:text-slate-200">
            {authStatus?.platform_info?.developer_name || "Azeez Ololade Musa"}
          </span>
          {authStatus?.platform_info?.support_email && (
            <>
              {" "}&middot; Support:{" "}
              <a
                href={`mailto:${authStatus.platform_info.support_email}`}
                className="font-semibold text-indigo-700 dark:text-indigo-300 hover:underline"
              >
                {authStatus.platform_info.support_email}
              </a>
            </>
          )}
        </footer>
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
                    if (s.is_claimed_by_me) {
                      window.location.href = `/?biz=${s.id}`;
                    } else {
                      setPasskeyModal({ store: s, mode: "verify_open" });
                    }
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl hover:bg-emerald-50 dark:hover:bg-emerald-950/40 text-emerald-700 dark:text-emerald-200 cursor-pointer"
                >
                  {openStoreMenu.store.is_claimed_by_me ? "Open Store Workspace" : "Open Store (Verify OTP)"}
                </button>
                {!openStoreMenu.store.is_claimed_by_me && (
                  <button
                    type="button"
                    onClick={() => {
                      const s = openStoreMenu.store;
                      setOpenStoreMenu(null);
                      setPasskeyModal({ store: s, mode: "claim" });
                    }}
                    className="w-full text-left px-3 py-2 rounded-xl hover:bg-indigo-50 dark:hover:bg-indigo-950/40 text-indigo-700 dark:text-indigo-200 cursor-pointer"
                  >
                    Mark as My Store (OTP)
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {/* EDIT STORE OWNER MODAL */}
      {editingOwner && (
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => {
            if (!savingOwnerEdit) setEditingOwner(null);
          }}
        >
          <form
            onSubmit={handleSaveOwnerEdit}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-3"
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
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => {
            if (!registeringBiz) setShowRegisterModal(false);
          }}
        >
          <form
            onSubmit={handleRegisterBusiness}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-3"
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
              Register a Business (for example, Acme Commerce) to connect your own store database APIs and give all your subscribers one unified AI assistant. New Businesses start Pending until Super Admin approves them.
            </p>
            <div>
              <label className="block text-[11px] font-bold mb-1">Business Name *</label>
              <input
                required
                minLength={2}
                value={newBizName}
                onChange={(e) => setNewBizName(e.target.value)}
                placeholder="e.g. Acme Commerce"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Slug (Optional)</label>
              <input
                value={newBizSlug}
                onChange={(e) => setNewBizSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""))}
                placeholder="acme"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Platform Base URL (Optional)</label>
              <input
                value={newBizApiBase}
                onChange={(e) => setNewBizApiBase(e.target.value)}
                placeholder="https://acme-commerce.example"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Stores Sync Endpoint (Optional)</label>
              <input
                value={newBizTenantsUrl}
                onChange={(e) => setNewBizTenantsUrl(e.target.value)}
                placeholder="https://acme-commerce.example/api/whatsflow/tenants"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1.5">Choose WhatsFlow Plan *</label>
              {loadingPublicPlans && !publicPlans ? (
                <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 p-3 text-center text-[11px] text-gray-500">
                  Loading WhatsFlow subscription plans...
                </div>
              ) : !publicPlans || publicPlanOrder.length === 0 ? (
                <div className="rounded-xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/50 dark:bg-amber-950/20 p-2.5 text-[11px] text-amber-800 dark:text-amber-200">
                  Plan list is unavailable right now; your Business will start on the starter tier cleanly.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-2">
                  {publicPlanOrder.map((tKey) => {
                    const pl = publicPlans[tKey];
                    if (!pl) return null;
                    const active = newBizPlan === tKey;
                    const enabledLabels = publicFeatureCatalog
                      .filter((f) => Boolean(pl.features?.[f.key]))
                      .map((f) => f.label);
                    return (
                      <button
                        key={tKey}
                        type="button"
                        onClick={() => setNewBizPlan(tKey)}
                        className={`text-left rounded-xl border p-2.5 transition cursor-pointer ${
                          active
                            ? "border-sky-600 bg-sky-50/70 dark:bg-sky-950/35 ring-2 ring-sky-500/30"
                            : "border-gray-200 dark:border-slate-700 bg-gray-50/60 dark:bg-slate-800/40 hover:border-sky-300"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span className="text-xs font-extrabold text-gray-900 dark:text-white">{pl.name}</span>
                            {pl.badge && (
                              <span className="px-1.5 py-0.5 rounded-full text-[9px] font-black uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-900/60 dark:text-indigo-200">
                                {pl.badge}
                              </span>
                            )}
                          </div>
                          <span className="text-xs font-black text-emerald-700 dark:text-emerald-300">
                            ₦{Number(pl.price_ngn || 0).toLocaleString()} / ${Number(pl.price_usd || 0).toLocaleString()}/mo
                          </span>
                        </div>
                        <div className="text-[11px] text-gray-600 dark:text-slate-300 mt-0.5">
                          {pl.tagline} ({enabledLabels.length}/{publicFeatureCatalog.length} features included)
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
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
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => {
            if (!sendingEscalation) setShowEscalateModal(false);
          }}
        >
          <form
            onSubmit={handleDirectEscalate}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-3"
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
        <div
          className="fixed inset-0 z-[80] bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => {
            if (!confirmBusy) setConfirmState(null);
          }}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-sm max-h-[90vh] overflow-y-auto p-5 space-y-3 shadow-2xl"
          >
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

      <StorePasskeyModal
        open={Boolean(passkeyModal)}
        title={
          passkeyModal?.mode === "verify_open"
            ? `Verify Store OTP to Open ${passkeyModal.store.name}`
            : `Mark ${passkeyModal?.store.name || "Store"} as My Store`
        }
        subtitle={
          passkeyModal?.mode === "verify_open"
            ? "Because you have not marked this store as yours yet, enter its 6-digit Store OTP to verify ownership and open it."
            : "Enter the 6-digit Store OTP so the AI brain recognizes this store as yours."
        }
        storeId={passkeyModal?.store.id}
        storeLabel={
          passkeyModal
            ? `${passkeyModal.store.name}${passkeyModal.store.store_code ? ` (#${passkeyModal.store.store_code})` : ""}`
            : undefined
        }
        mode={passkeyModal?.mode || "claim"}
        confirmLabel={passkeyModal?.mode === "verify_open" ? "Verify & Open Store" : "Verify & Mark as Mine"}
        onClose={() => setPasskeyModal(null)}
        onSuccess={() => {
          const target = passkeyModal;
          setPasskeyModal(null);
          if (target?.mode === "verify_open") {
            window.location.href = `/?biz=${target.store.id}`;
          } else if (activeBiz?.slug) {
            void loadBizChildren(activeBiz.slug);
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
            message: `Exported ${count} record(s) as ${format.toUpperCase()}.`,
          });
        }}
      />

      {Boolean(authStatus?.authenticated) && (
        <PortalCopilot
          portalScope="business"
          activeTab={activeTab}
          selectedBusinessId={activeBiz?.platform_business_id || 0}
          selectedPartnerSlug={activeBiz?.slug || selectedSlug}
          pagePath="/business"
        />
      )}
    </div>
  );
}
