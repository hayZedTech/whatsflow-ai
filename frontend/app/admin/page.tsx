"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import ResponsiveMobileCard, { MobileCardBadge } from "../../components/ResponsiveMobileCard";
import {
  ViewportDropdownPosition,
  computeViewportDropdownPosition,
  viewportDropdownStyle,
} from "../../lib/dropdownPosition";
import Pagination from "../../components/Pagination";
import AccountSettingsModal from "../../components/AccountSettingsModal";
import { emitPopupAlert, emitToastAlert } from "../../components/AlertSystem";
import LockScreen from "../../components/LockScreen";
import FileUploadDropzone from "../../components/FileUploadDropzone";
import PasswordInput from "../../components/PasswordInput";
import PhoneInput from "../../components/PhoneInput";
import UserProfileMenu from "../../components/UserProfileMenu";
import MessageLogPanel from "../../components/MessageLogPanel";
import AdminAiMemoryCard from "../../components/AdminAiMemoryCard";
import ExportModal from "../../components/ExportModal";
import PortalCopilot from "../../components/PortalCopilot";
import type { ExportDataset } from "../../lib/exportUtils";
import { StorePasskeyModal } from "../../components/StorePasskeyModal";
import {
  ButtonLoader,
  CardGridSkeleton,
  SectionSyncBadge,
  Spinner,
  TableSectionSkeleton,
} from "../../components/Loaders";
import { AuthStatus, apiFetch, clearOwnerToken, getOwnerToken, setOwnerToken } from "../../lib/auth";

interface OwnedStoreSummary {
  id: number;
  name: string;
  store_code: string;
  plan_tier: string;
  status: string;
  ai_enabled: boolean;
}

interface AdminUser {
  id: number;
  email: string;
  full_name: string;
  phone?: string;
  role: string;
  status: string;
  email_verified?: boolean;
  created_by_admin?: boolean;
  allowed_store_limit: number;
  owned_store_count: number;
  owned_stores?: OwnedStoreSummary[];
  notifications_enabled?: boolean;
  created_at: string | null;
}

interface TenantStore {
  id: number;
  name: string;
  store_code: string;
  external_store_id: string | null;
  partner_slug?: string;
  source?: string;
  industry?: string;
  plan_tier: "starter" | "growth" | "professional" | "enterprise";
  ai_enabled: boolean;
  directory_visible?: boolean;
  status: "active" | "suspended" | "pending_approval";
  approval_escalated?: boolean;
  approval_escalated_at?: string | null;
  open_help_requests?: number;
  monthly_message_limit: number;
  owner_user_id: number | null;
  owner_email: string | null;
  owner_name: string | null;
  has_dedicated_phone: boolean;
  staff_count: number;
  messages_this_month: number;
  is_claimed_by_me?: boolean;
}

interface SetupHelpRequest {
  id: number;
  business_id: number;
  business_name: string;
  store_code: string;
  requester_user_id: number | null;
  requester_email: string;
  requester_name: string;
  topic: string;
  message: string;
  allow_admin_access: boolean;
  status: "open" | "in_progress" | "resolved";
  admin_notes: string;
  partner_slug?: string;
  escalated_to_super_admin?: boolean;
  created_at: string | null;
  updated_at: string | null;
}

interface PartnerConnector {
  id: number;
  slug: string;
  name: string;
  api_base_url: string;
  tenants_sync_url: string;
  public_directory_url: string;
  has_secret: boolean;
  secret_preview: string;
  platform_business_id: number | null;
  whatsapp_number: string;
  status: "active" | "paused" | "pending_review";
  created_at: string | null;
  tenant_count: number;
  unified_assistant_name?: string;
  owner_user_id?: number | null;
  primary_owner_email?: string | null;
  primary_owner_name?: string | null;
  widget_enabled?: boolean;
  has_vault_pin?: boolean;
  vault_reset_requested?: boolean;
  subscription_plan?: "tier_1" | "tier_2" | "tier_3";
  subscription_plan_name?: string;
  feature_overrides?: Record<string, boolean>;
  enabled_features?: Record<string, boolean>;
  owners?: { user_id: number; email: string; full_name: string; role: string; is_primary?: boolean }[];
}

interface SaasFeatureItem {
  key: string;
  category?: string;
  category_key?: string;
  category_label: string;
  label: string;
  description: string;
}

interface SaasPlanConfig {
  key: "tier_1" | "tier_2" | "tier_3" | string;
  name: string;
  badge: string;
  tagline: string;
  price_ngn: number;
  price_usd: number;
  billing_label?: string;
  features: Record<string, boolean>;
}

interface PlatformBot {
  id: number;
  name: string;
  partner_slug?: string;
  assistant_name: string | null;
  welcome_message: string;
  business_summary: string | null;
  escalation_phone: string | null;
  owner_name: string | null;
  store_code: string | null;
  has_whatsapp_phone?: boolean;
  whatsapp_display_number?: string | null;
  ai_tone?: string;
  payment_mode?: string;
  developer_name?: string;
  support_email?: string;
  share_developer_in_ai?: boolean;
  logo_url?: string | null;
  chatbox_display_name?: string;
  widget_brand_color?: string;
  widget_button_label?: string;
}

interface SuperAdminPermissionItem {
  key: string;
  label: string;
  description: string;
  default: boolean;
}

interface MyStoreShortcut {
  id: number;
  name: string;
  store_code: string;
  plan_tier: string;
  ai_enabled: boolean;
  status: string;
}

interface AdminStats {
  total_stores: number;
  active_ai_stores: number;
  locked_stores: number;
  store_owners_count: number;
  messages_this_month: number;
}

interface BotCatalogSource {
  filename: string;
  chunk_count: number;
  updated_at: string | null;
  preview: string;
  source_url?: string | null;
}

interface AiObservabilitySummary {
  total_requests: number;
  error_count: number;
  error_rate_pct: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

interface AiObservabilityChannel {
  channel: string;
  requests: number;
  errors: number;
  avg_latency_ms: number;
  total_tokens: number;
}

interface AiObservabilityBusiness {
  business_id: number | null;
  workspace_name: string;
  requests: number;
  errors: number;
  avg_latency_ms: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

interface AiObservabilityTrace {
  id: number;
  business_id: number | null;
  workspace_name: string;
  channel: string;
  mode: string;
  actor_tier: string;
  model_name: string;
  latency_ms: number;
  total_tokens: number;
  tool_calls: string[];
  status: string;
  error_text: string;
  created_at: string;
}

interface AiObservabilityPayload {
  days: number;
  summary: AiObservabilitySummary;
  by_channel: AiObservabilityChannel[];
  by_business: AiObservabilityBusiness[];
  recent_traces: AiObservabilityTrace[];
}

export default function SuperAdminPage() {
  const [authMode, setAuthMode] = useState<"signin" | "bootstrap" | "passcode">("signin");
  const [authenticated, setAuthenticated] = useState(false);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [refreshingData, setRefreshingData] = useState(false);
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [bootstrapPasscode, setBootstrapPasscode] = useState("");
  const [bootstrapName, setBootstrapName] = useState("");
  const [bootstrapRole, setBootstrapRole] = useState<"super_admin" | "developer">("super_admin");
  const [passcodeInput, setPasscodeInput] = useState("");

  const [activeTab, setActiveTab] = useState<"platform" | "partners" | "tenants" | "owners" | "help" | "messages" | "roles">("platform");
  const [superAdminPerms, setSuperAdminPerms] = useState<Record<string, boolean>>({
    allow_open_any_store: false,
    allow_partner_vault_admin: true,
    allow_user_account_edits: true,
    allow_platform_ai_edits: true,
    enable_platform_chatbox_sound: true,
  });
  const [savedSuperAdminPerms, setSavedSuperAdminPerms] = useState<Record<string, boolean>>({
    allow_open_any_store: false,
    allow_partner_vault_admin: true,
    allow_user_account_edits: true,
    allow_platform_ai_edits: true,
    enable_platform_chatbox_sound: true,
  });
  const [superAdminPermCatalog, setSuperAdminPermCatalog] = useState<SuperAdminPermissionItem[]>([
    {
      key: "allow_open_any_store",
      label: "Open Any Store Workspace",
      description: "Allow Super Admin to open and inspect any store owner's dashboard via Open Store and Open Store to Assist.",
      default: false,
    },
    {
      key: "allow_partner_vault_admin",
      label: "Manage Partner Vaults & Secrets",
      description: "Allow rotating partner secrets, approving vault resets, and editing partner connectors.",
      default: true,
    },
    {
      key: "allow_user_account_edits",
      label: "Manage Users & Password Resets",
      description: "Allow editing user roles/limits and issuing password reset links for accounts.",
      default: true,
    },
    {
      key: "allow_platform_ai_edits",
      label: "Manage Platform AI Brain",
      description: "Allow editing Platform General AI prompts, knowledge sources, and WhatsApp AI tone.",
      default: true,
    },
    {
      key: "enable_platform_chatbox_sound",
      label: "Platform Chatbox Reply Sound",
      description: "Play a gentle WhatsApp-style chime when WhatsFlow Desk AI delivers a reply (visitors can still mute in widget settings).",
      default: true,
    },
  ]);
  const [savingAdminPerms, setSavingAdminPerms] = useState(false);
  const [expandedBusinessSlugs, setExpandedBusinessSlugs] = useState<Record<string, boolean>>({});
  const [expandedStoreGroups, setExpandedStoreGroups] = useState<Record<string, boolean>>({});
  const [myBusinesses, setMyBusinesses] = useState<{ slug: string; name: string; status: string }[]>([]);
  const [claimStoreTarget, setClaimStoreTarget] = useState<TenantStore | null>(null);
  const [viewingBusinessSlug, setViewingBusinessSlug] = useState<string | null>(null);
  const [partnerPage, setPartnerPage] = useState(1);
  const [partnerPageSize, setPartnerPageSize] = useState(10);
  const [storeOtpTtl, setStoreOtpTtl] = useState<number>(15);
  const [savedStoreOtpTtl, setSavedStoreOtpTtl] = useState<number>(15);
  const [savingOtpTtl, setSavingOtpTtl] = useState(false);
  const [whatsappAiTeachEnabled, setWhatsappAiTeachEnabled] = useState<boolean>(true);
  const [platformSupportEmail, setPlatformSupportEmail] = useState("");
  const [savedPlatformSupportEmail, setSavedPlatformSupportEmail] = useState("");
  const [retentionDays, setRetentionDays] = useState<number>(30);
  const [savedRetentionDays, setSavedRetentionDays] = useState<number>(30);
  const [savingRetention, setSavingRetention] = useState(false);
  const [runningRetentionCleanup, setRunningRetentionCleanup] = useState(false);
  const [savingSupportEmail, setSavingSupportEmail] = useState(false);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [myAiTone, setMyAiTone] = useState<string>("developer_technical");
  const [savingMyTone, setSavingMyTone] = useState(false);
  const [showAccountModal, setShowAccountModal] = useState(false);
  const [showPasscodeFallback, setShowPasscodeFallback] = useState(false);
  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    if (!errorMsg) return;
    emitPopupAlert({ variant: "error", title: "Action Failed", message: errorMsg });
    setErrorMsg("");
  }, [errorMsg]);

  useEffect(() => {
    if (!authError) return;
    emitPopupAlert({ variant: "error", title: "Authentication Error", message: authError });
    setAuthError("");
  }, [authError]);

  useEffect(() => {
    if (!notice) return;
    emitToastAlert({ variant: "success", title: "Updated", message: notice });
    setNotice("");
  }, [notice]);

  const [platformBot, setPlatformBot] = useState<PlatformBot | null>(null);
  const [platformBots, setPlatformBots] = useState<PlatformBot[]>([]);
  const [myStores, setMyStores] = useState<MyStoreShortcut[]>([]);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [tenants, setTenants] = useState<TenantStore[]>([]);
  const [partners, setPartners] = useState<PartnerConnector[]>([]);
  const [helpRequests, setHelpRequests] = useState<SetupHelpRequest[]>([]);

  // Dual-view search, vibrant filter chips & pagination states
  const [userSearch, setUserSearch] = useState("");
  const [userFilter, setUserFilter] = useState<
    "all" | "ready_to_approve" | "email_confirmed" | "unconfirmed_email" | "pending_review" | "approved" | "suspended"
  >("all");
  const [userPage, setUserPage] = useState(1);
  const [userPageSize, setUserPageSize] = useState(10);

  const [tenantSearch, setTenantSearch] = useState("");
  const [tenantFilter, setTenantFilter] = useState<"all" | "pending_approval" | "escalated" | "active" | "paused">("all");
  const [tenantPage, setTenantPage] = useState(1);
  const [tenantPageSize, setTenantPageSize] = useState(10);

  const [helpSearch, setHelpSearch] = useState("");
  const [helpFilter, setHelpFilter] = useState<"all" | "open" | "in_progress" | "resolved">("all");
  const [helpPage, setHelpPage] = useState(1);
  const [helpPageSize, setHelpPageSize] = useState(10);

  const [newOwnerPhone, setNewOwnerPhone] = useState("");
  const [adminConfirm, setAdminConfirm] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    tone: "amber" | "indigo" | "emerald" | "rose";
    requireNotes?: boolean;
    onConfirm: (notes: string) => Promise<void>;
  } | null>(null);
  const [adminConfirmNotes, setAdminConfirmNotes] = useState("");
  const [adminConfirmBusy, setAdminConfirmBusy] = useState(false);

  // New Partner Connector form & one-time credential reveal
  const [partnerName, setPartnerName] = useState("");
  const [partnerSlugInput, setPartnerSlugInput] = useState("");
  const [partnerApiBase, setPartnerApiBase] = useState("");
  const [partnerTenantsUrl, setPartnerTenantsUrl] = useState("");
  const [partnerWaNumber, setPartnerWaNumber] = useState("");
  const [newPartnerPlan, setNewPartnerPlan] = useState<string>("tier_3");
  const [creatingPartner, setCreatingPartner] = useState(false);

  // SaaS Plans & Feature Matrix states
  const [saasPlans, setSaasPlans] = useState<Record<string, SaasPlanConfig> | null>(null);
  const [savedSaasPlans, setSavedSaasPlans] = useState<Record<string, SaasPlanConfig> | null>(null);
  const [saasPlanOrder, setSaasPlanOrder] = useState<string[]>([]);
  const [saasFeatureCatalog, setSaasFeatureCatalog] = useState<SaasFeatureItem[]>([]);
  const [selectedPlanTier, setSelectedPlanTier] = useState<string>("tier_1");
  const [loadingSaasPlans, setLoadingSaasPlans] = useState(false);
  const [savingSaasPlans, setSavingSaasPlans] = useState(false);
  const [resettingSaasPlans, setResettingSaasPlans] = useState(false);
  const [editingPartnerPlan, setEditingPartnerPlan] = useState<string>("tier_3");
  const [editingPartnerOverrides, setEditingPartnerOverrides] = useState<Record<string, boolean>>({});
  const [showPartnerOverrides, setShowPartnerOverrides] = useState(false);
  const [savingPartnerPlanSlug, setSavingPartnerPlanSlug] = useState<string | null>(null);
  const [revealedPartnerCreds, setRevealedPartnerCreds] = useState<{
    slug: string;
    name: string;
    sync_secret: string;
    endpoints?: { sync_url?: string; sso_url?: string; widget_config_url?: string; widget_chat_url?: string };
  } | null>(null);
  const [syncingPartnerSlug, setSyncingPartnerSlug] = useState<string | null>(null);
  const [assigningOwnerSlug, setAssigningOwnerSlug] = useState<string | null>(null);
  const [removingOwnerKey, setRemovingOwnerKey] = useState<string | null>(null);
  const [rotatingSlug, setRotatingSlug] = useState<string | null>(null);
  const [togglingPartnerSlug, setTogglingPartnerSlug] = useState<string | null>(null);
  const [deletingPartnerSlug, setDeletingPartnerSlug] = useState<string | null>(null);
  const [resettingVaultSlug, setResettingVaultSlug] = useState<string | null>(null);
  const [ownerAssignEmails, setOwnerAssignEmails] = useState<Record<string, string>>({});
  const [primaryOwnerModal, setPrimaryOwnerModal] = useState<{
    slug: string;
    name: string;
    currentEmail: string;
    newEmail: string;
    fullName: string;
    updateExistingEmail: boolean;
  } | null>(null);
  const [notifyOwnerModal, setNotifyOwnerModal] = useState<{
    slug: string;
    name: string;
    ownerEmail: string;
    subject: string;
    message: string;
  } | null>(null);
  const [savingPartnerModal, setSavingPartnerModal] = useState(false);
  const [togglingTenantId, setTogglingTenantId] = useState<number | null>(null);
  const [actionUserId, setActionUserId] = useState<number | null>(null);
  const [updatingHelpId, setUpdatingHelpId] = useState<number | null>(null);
  const [deletingSourceName, setDeletingSourceName] = useState<string | null>(null);
  const [loadingTenants, setLoadingTenants] = useState(false);
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [loadingPartners, setLoadingPartners] = useState(false);
  const [loadingHelp, setLoadingHelp] = useState(false);
  const [loadingBotCatalog, setLoadingBotCatalog] = useState(false);

  // Platform bot form
  const [botName, setBotName] = useState("Platform General AI");
  const [botAssistant, setBotAssistant] = useState("Lina");
  const [botOwnerName, setBotOwnerName] = useState("Platform Admin");
  const [botWelcome, setBotWelcome] = useState("");
  const [botSummary, setBotSummary] = useState("");
  const [botEscalations, setBotEscalations] = useState<string[]>([""]);
  const [botSharedPhoneId, setBotSharedPhoneId] = useState("");
  const [botDisplayNumber, setBotDisplayNumber] = useState("");
  const [botDeveloperName, setBotDeveloperName] = useState("");
  const [botSupportEmail, setBotSupportEmail] = useState("");
  const [botShareDevInAi, setBotShareDevInAi] = useState(true);
  const [botLogoUrl, setBotLogoUrl] = useState<string | null>(null);
  const [botLogoPreviewFailed, setBotLogoPreviewFailed] = useState(false);
  const [uploadingBotLogo, setUploadingBotLogo] = useState(false);
  const [botChatboxName, setBotChatboxName] = useState("WhatsFlow Desk");
  const [botButtonLabel, setBotButtonLabel] = useState("Chat with Lina");
  const [botBrandColor, setBotBrandColor] = useState("#064e3b");
  const [savingBot, setSavingBot] = useState(false);
  const [faqFilename, setFaqFilename] = useState("platform_faq.txt");
  const [faqText, setFaqText] = useState("");
  const [savingFaq, setSavingFaq] = useState(false);
  const [botCatalogSources, setBotCatalogSources] = useState<BotCatalogSource[]>([]);
  const [botWebUrl, setBotWebUrl] = useState("");
  const [botWebFollow, setBotWebFollow] = useState(true);
  const [botPdfFile, setBotPdfFile] = useState<File | null>(null);
  const [importingBotUrl, setImportingBotUrl] = useState(false);
  const [uploadingBotPdf, setUploadingBotPdf] = useState(false);
  const [aiObsDays, setAiObsDays] = useState<1 | 7 | 30>(7);
  const [aiObs, setAiObs] = useState<AiObservabilityPayload | null>(null);
  const [loadingAiObs, setLoadingAiObs] = useState(false);
  const [pruningAiObs, setPruningAiObs] = useState(false);

  // Add Admin / Developer Login modal
  const [showAddUserModal, setShowAddUserModal] = useState(false);
  const [userFilterMenuPos, setUserFilterMenuPos] = useState<ViewportDropdownPosition | null>(null);
  const [newOwnerEmail, setNewOwnerEmail] = useState("");
  const [newOwnerName, setNewOwnerName] = useState("");
  const [newOwnerPassword, setNewOwnerPassword] = useState("");
  const [newOwnerRole, setNewOwnerRole] = useState<"super_admin" | "developer" | "store_owner">("developer");
  const [creatingUser, setCreatingUser] = useState(false);
  const [togglingBulkNotifs, setTogglingBulkNotifs] = useState(false);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);

  // Inline Legacy Store Link / Code Edit modal
  const [editingTenant, setEditingTenant] = useState<TenantStore | null>(null);

  // Super Admin Manage User Account modal, Owned Stores viewer & compact Actions dropdown
  const [editingUser, setEditingUser] = useState<{
    id: number;
    full_name: string;
    email: string;
    phone: string;
    role: string;
    status: string;
    email_verified: boolean;
    allowed_store_limit: number;
    new_password: string;
    created_at: string | null;
  } | null>(null);
  const [storesModalUser, setStoresModalUser] = useState<AdminUser | null>(null);
  const [openUserMenu, setOpenUserMenu] = useState<{
    user: AdminUser;
    pos: ViewportDropdownPosition;
  } | null>(null);

  const loadBotCatalog = useCallback(async (botId: number) => {
    setLoadingBotCatalog(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${botId}/catalog`);
      if (res.ok) {
        const list = await res.json();
        setBotCatalogSources(Array.isArray(list) ? list : []);
      } else {
        const err = await res.json().catch(() => ({}));
        setErrorMsg(err.detail || "Could not load indexed knowledge sources.");
      }
    } catch {
      setErrorMsg("Network error loading knowledge sources.");
    } finally {
      setLoadingBotCatalog(false);
    }
  }, []);

  const populateBotForm = useCallback((bot: PlatformBot | null) => {
    setPlatformBot(bot);
    if (!bot) {
      setBotCatalogSources([]);
      return;
    }
    setBotName(bot.name || "Platform General AI");
    setBotAssistant(bot.assistant_name || "Lina");
    setBotOwnerName(bot.owner_name || "Platform Admin");
    setBotWelcome(bot.welcome_message || "");
    setBotSummary(bot.business_summary || "");
    const parsedEsc = (bot.escalation_phone || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 5);
    setBotEscalations(parsedEsc.length > 0 ? parsedEsc : [""]);
    setBotDisplayNumber(bot.whatsapp_display_number || "");
    setBotDeveloperName(bot.developer_name || "");
    setBotSupportEmail(bot.support_email || "");
    setBotShareDevInAi(bot.share_developer_in_ai !== false);
    setBotLogoUrl(bot.logo_url || null);
    setBotLogoPreviewFailed(false);
    setBotChatboxName(bot.chatbox_display_name || "WhatsFlow Desk");
    setBotButtonLabel(
      bot.widget_button_label || `Chat with ${(bot.assistant_name || "Lina").trim()}`
    );
    setBotBrandColor(bot.widget_brand_color || "#064e3b");
    void loadBotCatalog(bot.id);
  }, [loadBotCatalog]);

  const refreshSection = useCallback(
    async (sections: ("overview" | "users" | "tenants" | "partners" | "help" | "saas_plans")[]) => {
      const failedSections: string[] = [];
      const tasks: Promise<void>[] = [];
      if (sections.includes("overview")) {
        tasks.push(
          apiFetch("/api/v1/admin/overview")
            .then(async (r) => {
              if (!r.ok) {
                failedSections.push("overview");
                return;
              }
              const ovData = await r.json();
              setStats(ovData.stats || null);
              setMyStores(Array.isArray(ovData.my_stores) ? ovData.my_stores : []);
            })
            .catch(() => {
              failedSections.push("overview");
            })
        );
      }
      if (sections.includes("users")) {
        setLoadingUsers(true);
        tasks.push(
          apiFetch("/api/v1/admin/users")
            .then(async (r) => {
              if (r.ok) setUsers(await r.json());
              else failedSections.push("users");
            })
            .catch(() => {
              failedSections.push("users");
            })
            .finally(() => setLoadingUsers(false))
        );
      }
      if (sections.includes("tenants")) {
        setLoadingTenants(true);
        tasks.push(
          apiFetch("/api/v1/admin/tenants")
            .then(async (r) => {
              if (r.ok) setTenants(await r.json());
              else failedSections.push("businesses");
            })
            .catch(() => {
              failedSections.push("businesses");
            })
            .finally(() => setLoadingTenants(false))
        );
      }
      if (sections.includes("partners")) {
        setLoadingPartners(true);
        tasks.push(
          apiFetch("/api/v1/admin/partners")
            .then(async (r) => {
              if (r.ok) setPartners(await r.json());
              else failedSections.push("partners");
            })
            .catch(() => {
              failedSections.push("partners");
            })
            .finally(() => setLoadingPartners(false))
        );
      }
      if (sections.includes("saas_plans")) {
        setLoadingSaasPlans(true);
        tasks.push(
          apiFetch("/api/v1/admin/saas-plans")
            .then(async (r) => {
              if (r.ok) {
                const d = await r.json();
                if (d?.plans && typeof d.plans === "object") {
                  setSaasPlans(d.plans);
                  setSavedSaasPlans(JSON.parse(JSON.stringify(d.plans)));
                }
                if (Array.isArray(d?.plan_order)) setSaasPlanOrder(d.plan_order);
                if (Array.isArray(d?.feature_catalog)) setSaasFeatureCatalog(d.feature_catalog);
              } else {
                failedSections.push("SaaS plans");
              }
            })
            .catch(() => {
              failedSections.push("SaaS plans");
            })
            .finally(() => setLoadingSaasPlans(false))
        );
      }
      if (sections.includes("help")) {
        setLoadingHelp(true);
        tasks.push(
          apiFetch("/api/v1/admin/help-requests")
            .then(async (r) => {
              if (r.ok) setHelpRequests(await r.json());
              else failedSections.push("help requests");
            })
            .catch(() => {
              failedSections.push("help requests");
            })
            .finally(() => setLoadingHelp(false))
        );
      }
      await Promise.allSettled(tasks);
      if (failedSections.length > 0) {
        setErrorMsg(`Could not refresh ${failedSections.join(", ")}. Check connection and retry.`);
      }
    },
    []
  );

  const loadAdminData = useCallback(async (opts?: { showFullLoader?: boolean }) => {
    let hadWarmBoot = false;
    const tok = getOwnerToken();
    if (opts?.showFullLoader && typeof window !== "undefined" && tok) {
      try {
        const cachedRaw = window.sessionStorage.getItem("whatsflow_admin_boot_v1");
        if (cachedRaw) {
          const parsed = JSON.parse(cachedRaw) as {
            authStatus?: AuthStatus;
            ovData?: Record<string, unknown>;
            ts?: number;
          };
          if (parsed?.authStatus?.authenticated && parsed?.ovData && Date.now() - Number(parsed.ts || 0) < 180_000) {
            hadWarmBoot = true;
            setAuthStatus(parsed.authStatus);
            setAuthenticated(true);
            setStats((parsed.ovData.stats as AdminStats) || null);
            setMyStores(Array.isArray(parsed.ovData.my_stores) ? (parsed.ovData.my_stores as OwnedStoreSummary[]) : []);
            setMyBusinesses(
              Array.isArray(parsed.ovData.my_businesses)
                ? (parsed.ovData.my_businesses as { slug: string; name: string; status: string }[])
                : []
            );
            setCheckingAuth(false);
          }
        }
      } catch {
        // ignore cache error
      }
    }
    if (opts?.showFullLoader && !hadWarmBoot) setCheckingAuth(true);
    else setRefreshingData(true);
    setErrorMsg("");
    try {
      const [statusRes, ovRes] = await Promise.all([
        apiFetch("/api/v1/auth/status"),
        apiFetch("/api/v1/admin/overview"),
      ]);
      let stData: AuthStatus | null = null;
      if (statusRes.ok) {
        stData = await statusRes.json();
        setAuthStatus(stData);
        if (stData?.user?.preferred_ai_tone) {
          setMyAiTone(stData.user.preferred_ai_tone);
        }
      }
      if (ovRes.status === 401 || ovRes.status === 403) {
        setAuthenticated(false);
        return;
      }
      if (!ovRes.ok) throw new Error(`Failed loading admin overview (HTTP ${ovRes.status})`);
      const ovData = await ovRes.json();
      setAuthenticated(true);
      if (stData && typeof window !== "undefined") {
        try {
          window.sessionStorage.setItem(
            "whatsflow_admin_boot_v1",
            JSON.stringify({ authStatus: stData, ovData, ts: Date.now() })
          );
        } catch {
          // ignore quota
        }
      }
      setShowPasscodeFallback(false);
      setStats(ovData.stats || null);
      setMyStores(Array.isArray(ovData.my_stores) ? ovData.my_stores : []);
      setMyBusinesses(Array.isArray(ovData.my_businesses) ? ovData.my_businesses : []);
      if (ovData.super_admin_permissions && typeof ovData.super_admin_permissions === "object") {
        setSuperAdminPerms(ovData.super_admin_permissions);
        setSavedSuperAdminPerms(ovData.super_admin_permissions);
      }
      if (Array.isArray(ovData.super_admin_permission_catalog) && ovData.super_admin_permission_catalog.length > 0) {
        setSuperAdminPermCatalog(ovData.super_admin_permission_catalog);
      }
      if (typeof ovData.store_otp_ttl_minutes === "number") {
        setStoreOtpTtl(ovData.store_otp_ttl_minutes);
        setSavedStoreOtpTtl(ovData.store_otp_ttl_minutes);
      }
      if (typeof ovData.platform_support_email === "string") {
        setPlatformSupportEmail(ovData.platform_support_email);
        setSavedPlatformSupportEmail(ovData.platform_support_email);
      }
      if (typeof ovData.log_retention_days === "number") {
        setRetentionDays(ovData.log_retention_days);
        setSavedRetentionDays(ovData.log_retention_days);
      }
      if (typeof ovData.whatsapp_ai_teach_enabled === "boolean") {
        setWhatsappAiTeachEnabled(ovData.whatsapp_ai_teach_enabled);
      }
      const rawBots: PlatformBot[] = Array.isArray(ovData.platform_bots)
        ? ovData.platform_bots
        : ovData.platform_bot
        ? [ovData.platform_bot]
        : [];
      const platformOnlyBots = rawBots.filter((b) => !(b.partner_slug || "").trim());
      const allBots = platformOnlyBots.length > 0 ? platformOnlyBots : rawBots;
      setPlatformBots(allBots);
      const bot: PlatformBot | null = allBots[0] || ovData.platform_bot || null;
      populateBotForm(bot);
      setCheckingAuth(false);
      // Fire each admin table fetch independently so completed sections unlock immediately
      void refreshSection(["users", "tenants", "partners", "help", "saas_plans"]);
      void loadAiObservability(aiObsDays);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load admin console");
    } finally {
      setCheckingAuth(false);
      setRefreshingData(false);
    }
  }, [populateBotForm, refreshSection]);

  const userCounts = useMemo(() => {
    const counts = {
      all: users.length,
      ready_to_approve: 0,
      email_confirmed: 0,
      unconfirmed_email: 0,
      pending_review: 0,
      approved: 0,
      suspended: 0,
    };
    for (const u of users) {
      const verified = u.email_verified !== false;
      if (verified) counts.email_confirmed += 1;
      else counts.unconfirmed_email += 1;
      if (u.status === "pending_review") counts.pending_review += 1;
      if (u.status === "active") counts.approved += 1;
      if (u.status === "suspended") counts.suspended += 1;
      if (verified && u.status === "pending_review") counts.ready_to_approve += 1;
    }
    return counts;
  }, [users]);

  const filteredUsers = useMemo(() => {
    const q = userSearch.trim().toLowerCase();
    return users.filter((u) => {
      const verified = u.email_verified !== false;
      if (userFilter === "ready_to_approve" && !(verified && u.status === "pending_review")) return false;
      if (userFilter === "email_confirmed" && !verified) return false;
      if (userFilter === "unconfirmed_email" && verified) return false;
      if (userFilter === "pending_review" && u.status !== "pending_review") return false;
      if (userFilter === "approved" && u.status !== "active") return false;
      if (userFilter === "suspended" && u.status !== "suspended") return false;
      if (!q) return true;
      const storeMatch = (u.owned_stores || []).some(
        (s) => s.name.toLowerCase().includes(q) || s.store_code.toLowerCase().includes(q)
      );
      return (
        u.email.toLowerCase().includes(q) ||
        (u.full_name || "").toLowerCase().includes(q) ||
        (u.phone || "").toLowerCase().includes(q) ||
        u.role.toLowerCase().includes(q) ||
        storeMatch
      );
    });
  }, [users, userSearch, userFilter]);

  const totalUserPages = Math.max(1, Math.ceil(filteredUsers.length / userPageSize));
  const safeUserPage = Math.min(Math.max(1, userPage), totalUserPages);
  useEffect(() => {
    if (userPage !== safeUserPage) setUserPage(safeUserPage);
  }, [userPage, safeUserPage]);

  const paginatedUsers = useMemo(() => {
    const start = (safeUserPage - 1) * userPageSize;
    return filteredUsers.slice(start, start + userPageSize);
  }, [filteredUsers, safeUserPage, userPageSize]);

  const tenantCounts = useMemo(() => {
    const businessTenants = tenants.filter((t) => Boolean((t.partner_slug || "").trim()));
    const counts = { all: businessTenants.length, pending_approval: 0, escalated: 0, active: 0, paused: 0 };
    for (const t of businessTenants) {
      if (t.status === "pending_approval") counts.pending_approval += 1;
      if (t.approval_escalated && t.status === "pending_approval") counts.escalated += 1;
      if (t.status === "active" && t.ai_enabled) counts.active += 1;
      if (t.status === "suspended" || (t.status === "active" && !t.ai_enabled)) counts.paused += 1;
    }
    return counts;
  }, [tenants]);

  const filteredTenants = useMemo(() => {
    const q = tenantSearch.trim().toLowerCase();
    return tenants.filter((t) => {
      if (!(t.partner_slug || "").trim()) return false;
      if (tenantFilter === "pending_approval" && t.status !== "pending_approval") return false;
      if (tenantFilter === "escalated" && !(t.approval_escalated && t.status === "pending_approval")) return false;
      if (tenantFilter === "active" && !(t.status === "active" && t.ai_enabled)) return false;
      if (tenantFilter === "paused" && !(t.status === "suspended" || (t.status === "active" && !t.ai_enabled))) return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        (t.store_code || "").toLowerCase().includes(q) ||
        (t.owner_name || "").toLowerCase().includes(q) ||
        (t.owner_email || "").toLowerCase().includes(q) ||
        (t.industry || "").toLowerCase().includes(q)
      );
    });
  }, [tenants, tenantSearch, tenantFilter]);

  const totalTenantPages = Math.max(1, Math.ceil(filteredTenants.length / tenantPageSize));
  const safeTenantPage = Math.min(Math.max(1, tenantPage), totalTenantPages);
  useEffect(() => {
    if (tenantPage !== safeTenantPage) setTenantPage(safeTenantPage);
  }, [tenantPage, safeTenantPage]);

  const paginatedTenants = useMemo(() => {
    const start = (safeTenantPage - 1) * tenantPageSize;
    return filteredTenants.slice(start, start + tenantPageSize);
  }, [filteredTenants, safeTenantPage, tenantPageSize]);

  const canOpenAnyStore = Boolean(superAdminPerms.allow_open_any_store);
  const viewingBusiness = useMemo(
    () => (viewingBusinessSlug ? partners.find((p) => p.slug === viewingBusinessSlug) || null : null),
    [partners, viewingBusinessSlug]
  );
  const totalPartnerPages = Math.max(1, Math.ceil(partners.length / partnerPageSize));
  const safePartnerPage = Math.min(Math.max(1, partnerPage), totalPartnerPages);
  const paginatedPartners = useMemo(() => {
    const start = (safePartnerPage - 1) * partnerPageSize;
    return partners.slice(start, start + partnerPageSize);
  }, [partners, safePartnerPage, partnerPageSize]);
  const adminPermsDirty = useMemo(
    () =>
      Object.keys(superAdminPerms).some(
        (k) => Boolean(superAdminPerms[k]) !== Boolean(savedSuperAdminPerms[k])
      ),
    [superAdminPerms, savedSuperAdminPerms]
  );

  const groupedFilteredTenants = useMemo(() => {
    const partnerNameMap = new Map<string, string>();
    for (const p of partners) {
      partnerNameMap.set(p.slug.toLowerCase(), p.name);
    }
    const groups = new Map<string, { key: string; businessName: string; isPartner: boolean; stores: TenantStore[] }>();
    for (const t of filteredTenants) {
      const slug = (t.partner_slug || "").trim().toLowerCase();
      if (!slug) continue;
      if (!groups.has(slug)) {
        groups.set(slug, {
          key: slug,
          businessName: partnerNameMap.get(slug) || slug.toUpperCase(),
          isPartner: true,
          stores: [],
        });
      }
      groups.get(slug)!.stores.push(t);
    }
    return Array.from(groups.values());
  }, [filteredTenants, partners]);

  async function handleSaveAdminPermissions() {
    setSavingAdminPerms(true);
    try {
      const res = await apiFetch("/api/v1/admin/roles-permissions", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ permissions: superAdminPerms }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || `HTTP ${res.status}`);
      }
      const d = await res.json();
      if (d.permissions) {
        setSuperAdminPerms(d.permissions);
        setSavedSuperAdminPerms(d.permissions);
      }
      setNotice("Super Admin roles & permissions updated.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save Super Admin permissions");
    } finally {
      setSavingAdminPerms(false);
    }
  }

  const saasPlansDirty = useMemo(() => {
    if (!saasPlans || !savedSaasPlans) return false;
    return JSON.stringify(saasPlans) !== JSON.stringify(savedSaasPlans);
  }, [saasPlans, savedSaasPlans]);

  const groupedSaasCategories = useMemo(() => {
    const groups: { key: string; label: string; items: SaasFeatureItem[] }[] = [];
    const byKey: Record<string, { key: string; label: string; items: SaasFeatureItem[] }> = {};
    for (const item of saasFeatureCatalog) {
      const catKey = item.category || item.category_key || "general";
      if (!byKey[catKey]) {
        const g = { key: catKey, label: item.category_label, items: [] as SaasFeatureItem[] };
        byKey[catKey] = g;
        groups.push(g);
      }
      byKey[catKey].items.push(item);
    }
    return groups;
  }, [saasFeatureCatalog]);

  useEffect(() => {
    if (!viewingBusinessSlug) {
      setShowPartnerOverrides(false);
      return;
    }
    const target = partners.find((item) => item.slug === viewingBusinessSlug);
    if (target) {
      setEditingPartnerPlan(target.subscription_plan || "tier_3");
      setEditingPartnerOverrides({ ...(target.feature_overrides || {}) });
    }
  }, [viewingBusinessSlug, partners]);

  async function handleSaveSaasPlans() {
    if (!saasPlans) return;
    setSavingSaasPlans(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/admin/saas-plans", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plans: saasPlans }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (data?.plans) {
        setSaasPlans(data.plans);
        setSavedSaasPlans(JSON.parse(JSON.stringify(data.plans)));
      }
      if (Array.isArray(data?.feature_catalog)) setSaasFeatureCatalog(data.feature_catalog);
      setNotice("WhatsFlow SaaS plans and feature permissions updated across all workspaces.");
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed saving SaaS plans");
    } finally {
      setSavingSaasPlans(false);
    }
  }

  async function handleResetSaasPlans() {
    setResettingSaasPlans(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/admin/saas-plans/reset", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (data?.plans) {
        setSaasPlans(data.plans);
        setSavedSaasPlans(JSON.parse(JSON.stringify(data.plans)));
      }
      if (Array.isArray(data?.feature_catalog)) setSaasFeatureCatalog(data.feature_catalog);
      setNotice("SaaS plans reset to default tier permissions.");
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed resetting SaaS plans");
    } finally {
      setResettingSaasPlans(false);
    }
  }

  async function handleSavePartnerPlan(slug: string) {
    setSavingPartnerPlanSlug(slug);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/plan`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          subscription_plan: editingPartnerPlan || "tier_3",
          feature_overrides: editingPartnerOverrides,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setNotice(`Updated subscription plan for "${slug}" to ${data.subscription_plan_name || editingPartnerPlan}.`);
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed updating business subscription plan");
    } finally {
      setSavingPartnerPlanSlug(null);
    }
  }

  async function handleSaveStoreOtpTtl() {
    const clean = Math.max(1, Math.min(Math.round(Number(storeOtpTtl) || 15), 10080));
    setSavingOtpTtl(true);
    try {
      const res = await apiFetch("/api/v1/admin/otp-settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ttl_minutes: clean }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      const updated = Number(d.ttl_minutes || clean);
      setStoreOtpTtl(updated);
      setSavedStoreOtpTtl(updated);
      setNotice(`Store OTP expiration timer set to ${updated} minute(s).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save Store OTP timer");
    } finally {
      setSavingOtpTtl(false);
    }
  }

  async function handleSavePlatformSupportEmail() {
    setSavingSupportEmail(true);
    try {
      const res = await apiFetch("/api/v1/admin/support-settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ support_email: platformSupportEmail.trim() }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      const updated = String(d.support_email || "");
      setPlatformSupportEmail(updated);
      setSavedPlatformSupportEmail(updated);
      setNotice("WhatsFlow Support Email updated.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save WhatsFlow Support Email");
    } finally {
      setSavingSupportEmail(false);
    }
  }

  async function handleSaveRetentionPolicy() {
    setSavingRetention(true);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch("/api/v1/admin/retention-policy", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ retention_days: retentionDays }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed saving retention policy");
      const saved = typeof data.retention_days === "number" ? data.retention_days : retentionDays;
      setRetentionDays(saved);
      setSavedRetentionDays(saved);
      setNotice(
        saved === 0
          ? "Auto-cleanup disabled (logs kept until manually deleted)."
          : `Auto-cleanup set to ${saved} days for deleted logs and Cloudinary media.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed saving retention policy");
    } finally {
      setSavingRetention(false);
    }
  }

  async function handleRunRetentionNow() {
    setRunningRetentionCleanup(true);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch("/api/v1/admin/retention-policy/run", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed running storage cleanup");
      setNotice(`Storage cleanup completed: purged ${data.purged_count || 0} expired log(s) and cleaned Cloudinary media.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Cleanup failed");
    } finally {
      setRunningRetentionCleanup(false);
    }
  }

  const helpCounts = useMemo(() => {
    const counts = { all: helpRequests.length, open: 0, in_progress: 0, resolved: 0 };
    for (const r of helpRequests) {
      if (r.status === "open") counts.open += 1;
      else if (r.status === "in_progress") counts.in_progress += 1;
      else if (r.status === "resolved") counts.resolved += 1;
    }
    return counts;
  }, [helpRequests]);

  const filteredHelp = useMemo(() => {
    const q = helpSearch.trim().toLowerCase();
    return helpRequests.filter((r) => {
      if (helpFilter !== "all" && r.status !== helpFilter) return false;
      if (!q) return true;
      return (
        r.business_name.toLowerCase().includes(q) ||
        r.requester_email.toLowerCase().includes(q) ||
        r.requester_name.toLowerCase().includes(q) ||
        r.topic.toLowerCase().includes(q) ||
        r.message.toLowerCase().includes(q)
      );
    });
  }, [helpRequests, helpSearch, helpFilter]);

  const totalHelpPages = Math.max(1, Math.ceil(filteredHelp.length / helpPageSize));
  const safeHelpPage = Math.min(Math.max(1, helpPage), totalHelpPages);
  useEffect(() => {
    if (helpPage !== safeHelpPage) setHelpPage(safeHelpPage);
  }, [helpPage, safeHelpPage]);

  const paginatedHelp = useMemo(() => {
    const start = (safeHelpPage - 1) * helpPageSize;
    return filteredHelp.slice(start, start + helpPageSize);
  }, [filteredHelp, safeHelpPage, helpPageSize]);

  useEffect(() => {
    void loadAdminData();
  }, [loadAdminData]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    function onExpired() {
      setCheckingAuth(false);
      setAuthenticated(false);
      setTenants([]);
      setUsers([]);
      setPartners([]);
      setHelpRequests([]);
      setMyStores([]);
      emitPopupAlert({
        variant: "warning",
        title: "Session Expired",
        message: "Your admin session has expired. Please sign in again.",
      });
    }
    window.addEventListener("whatsflow:session-expired", onExpired);
    return () => window.removeEventListener("whatsflow:session-expired", onExpired);
  }, []);

  useEffect(() => {
    if (!openUserMenu && !userFilterMenuPos) return;
    const close = () => {
      setOpenUserMenu(null);
      setUserFilterMenuPos(null);
    };
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [openUserMenu, userFilterMenuPos]);

  useEffect(() => {
    const anyModal =
      Boolean(adminConfirm) ||
      Boolean(editingTenant) ||
      Boolean(editingUser) ||
      Boolean(storesModalUser) ||
      showAddUserModal ||
      Boolean(primaryOwnerModal) ||
      Boolean(notifyOwnerModal);
    if (!anyModal) return;
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      if (adminConfirm && !adminConfirmBusy) setAdminConfirm(null);
      else if (editingTenant && togglingTenantId !== editingTenant.id) setEditingTenant(null);
      else if (editingUser && actionUserId !== editingUser.id) setEditingUser(null);
      else if (storesModalUser) setStoresModalUser(null);
      else if (showAddUserModal && !creatingUser) setShowAddUserModal(false);
      else if (primaryOwnerModal && !savingPartnerModal) setPrimaryOwnerModal(null);
      else if (notifyOwnerModal && !savingPartnerModal) setNotifyOwnerModal(null);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    adminConfirm,
    adminConfirmBusy,
    editingTenant,
    togglingTenantId,
    editingUser,
    actionUserId,
    storesModalUser,
    showAddUserModal,
    creatingUser,
    primaryOwnerModal,
    notifyOwnerModal,
    savingPartnerModal,
  ]);

  async function handleAdminAuth(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError("");
    try {
      let res: Response;
      if (authMode === "signin") {
        res = await apiFetch("/api/v1/auth/login-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: loginEmail.trim(), password: loginPassword, portal: "admin" }),
        });
      } else if (authMode === "bootstrap") {
        res = await apiFetch("/api/v1/admin/bootstrap", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            passcode: bootstrapPasscode.trim(),
            email: loginEmail.trim(),
            password: loginPassword,
            full_name: bootstrapName.trim(),
            role: bootstrapRole,
          }),
        });
      } else {
        res = await apiFetch("/api/v1/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passcode: passcodeInput.trim() }),
        });
      }
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Authentication failed");
      setOwnerToken(data.token);
      setLoginPassword("");
      setPasscodeInput("");
      setBootstrapPasscode("");
      await loadAdminData();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleSavePlatformBot(e: React.FormEvent) {
    e.preventDefault();
    if (!platformBot) return;
    setSavingBot(true);
    setNotice("");
    setErrorMsg("");
    try {
      const payload = {
        name: botName.trim() || "WhatsFlow Platform AI",
        assistant_name: botAssistant.trim() || "Lina",
        industry: "software_saas",
        ai_tone: platformBot.ai_tone || "formal",
        welcome_message:
          botWelcome.trim() ||
          "Hello! Welcome to WhatsFlow AI. Ask me about multi-tenant WhatsApp & web AI assistants, business plans, onboarding, or connecting your store.",
        escalation_phone: botEscalations.map((s) => s.trim()).filter(Boolean).slice(0, 5).join(", ") || null,
        whatsapp_phone_id: botSharedPhoneId.trim() || null,
        whatsapp_display_number: botDisplayNumber.trim() || "",
        payment_mode: platformBot.payment_mode || "paystack",
        owner_name: botOwnerName.trim() || "WhatsFlow Admin",
        business_summary: botSummary.trim() || null,
        developer_name: botDeveloperName.trim(),
        support_email: botSupportEmail.trim(),
        share_developer_in_ai: botShareDevInAi,
        chatbox_display_name: botChatboxName.trim(),
        widget_button_label: botButtonLabel.trim(),
        widget_brand_color: /^#[0-9a-fA-F]{6}$/.test(botBrandColor.trim()) ? botBrandColor.trim() : "#064e3b",
      };
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const rawText = await res.text();
      let data: Record<string, unknown> = {};
      if (rawText) {
        try {
          data = JSON.parse(rawText) as Record<string, unknown>;
        } catch {
          data = {};
        }
      }
      if (!res.ok) {
        throw new Error(
          (typeof data.detail === "string" && data.detail) ||
            (rawText && !rawText.trim().startsWith("<") ? rawText.slice(0, 200) : "") ||
            `Failed saving Platform Assistant settings (HTTP ${res.status})`
        );
      }
      const mergedBot: PlatformBot = {
        ...platformBot,
        ...(data as unknown as Partial<PlatformBot>),
        developer_name:
          typeof data.developer_name === "string" ? data.developer_name : payload.developer_name,
        support_email:
          typeof data.support_email === "string" ? data.support_email : payload.support_email,
        share_developer_in_ai:
          typeof data.share_developer_in_ai === "boolean"
            ? data.share_developer_in_ai
            : payload.share_developer_in_ai,
      };
      populateBotForm(mergedBot);
      setPlatformBots((prev) => prev.map((b) => (b.id === mergedBot.id ? { ...b, ...mergedBot } : b)));
      setBotSharedPhoneId("");
      if (typeof window !== "undefined") {
        try {
          window.sessionStorage.removeItem("whatsflow_admin_boot_v1");
          const wObj = window as unknown as { __wfRefreshConfig?: () => void };
          if (typeof wObj.__wfRefreshConfig === "function") wObj.__wfRefreshConfig();
        } catch {
          // ignore storage errors
        }
      }
      setNotice("Platform Assistant settings updated cleanly.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSavingBot(false);
    }
  }

  async function handleUploadPlatformFaq(e: React.FormEvent) {
    e.preventDefault();
    if (!platformBot || faqText.trim().length < 10) return;
    setSavingFaq(true);
    setNotice("");
    setErrorMsg("");
    try {
      const targetName = faqFilename.trim() || "platform_faq.txt";
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/catalog/text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: targetName, raw_text: faqText.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed saving Platform FAQ");
      setFaqText("");
      await loadBotCatalog(platformBot.id);
      setNotice(`Indexed "${data.filename}" (${data.chunks_stored} chunks) for ${platformBot.name}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setSavingFaq(false);
    }
  }

  async function handleImportPlatformUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!platformBot || !botWebUrl.trim() || importingBotUrl) return;
    setImportingBotUrl(true);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/catalog/url`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: botWebUrl.trim(), follow_links: botWebFollow }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Website import failed");
      setBotWebUrl("");
      await loadBotCatalog(platformBot.id);
      setNotice(`Imported ${data.pages_indexed?.length || 1} page(s) (${data.chunks_stored} chunks) for ${platformBot.name}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Website import failed");
    } finally {
      setImportingBotUrl(false);
    }
  }

  async function handleUploadPlatformPdf(e: React.FormEvent) {
    e.preventDefault();
    if (!platformBot || !botPdfFile || uploadingBotPdf) return;
    setUploadingBotPdf(true);
    setNotice("");
    setErrorMsg("");
    try {
      const fd = new FormData();
      fd.append("file", botPdfFile);
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/catalog/pdf`, { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "PDF upload failed");
      setBotPdfFile(null);
      await loadBotCatalog(platformBot.id);
      setNotice(`Uploaded PDF "${data.filename}" (${data.chunks_stored} chunks) for ${platformBot.name}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "PDF upload failed");
    } finally {
      setUploadingBotPdf(false);
    }
  }

  async function handleUploadPlatformLogo(file: File | null) {
    if (!file || !platformBot || uploadingBotLogo) return;
    setUploadingBotLogo(true);
    setErrorMsg("");
    setNotice("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiFetch("/api/v1/admin/platform-bot/logo", {
        method: "POST",
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not upload platform logo.");
      const nextUrl = (data.logo_url as string) || null;
      setBotLogoUrl(nextUrl);
      setBotLogoPreviewFailed(false);
      setPlatformBot((prev) => (prev ? { ...prev, logo_url: nextUrl } : prev));
      setPlatformBots((prev) => prev.map((b) => (b.id === platformBot.id ? { ...b, logo_url: nextUrl } : b)));
      if (typeof window !== "undefined") {
        const wObj = window as unknown as { __wfRefreshConfig?: () => void };
        if (typeof wObj.__wfRefreshConfig === "function") wObj.__wfRefreshConfig();
      }
      setNotice("Uploaded WhatsFlow Chatbox Logo cleanly.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Logo upload failed.");
    } finally {
      setUploadingBotLogo(false);
    }
  }

  async function handleRemovePlatformLogo() {
    if (!platformBot || uploadingBotLogo) return;
    setUploadingBotLogo(true);
    setErrorMsg("");
    try {
      const res = await apiFetch("/api/v1/admin/platform-bot/logo", { method: "DELETE" });
      if (!res.ok) throw new Error("Could not remove platform logo.");
      setBotLogoUrl(null);
      setPlatformBot((prev) => (prev ? { ...prev, logo_url: null } : prev));
      setPlatformBots((prev) => prev.map((b) => (b.id === platformBot.id ? { ...b, logo_url: null } : b)));
      if (typeof window !== "undefined") {
        const wObj = window as unknown as { __wfRefreshConfig?: () => void };
        if (typeof wObj.__wfRefreshConfig === "function") wObj.__wfRefreshConfig();
      }
      setNotice("Removed custom WhatsFlow Chatbox Logo. Widget displays brand initials.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Remove failed.");
    } finally {
      setUploadingBotLogo(false);
    }
  }

  async function loadAiObservability(daysVal: 1 | 7 | 30 = aiObsDays) {
    setLoadingAiObs(true);
    try {
      const res = await apiFetch(`/api/v1/admin/ai-observability?days=${daysVal}&limit=25`);
      if (res.ok) {
        const d = await res.json();
        if (d && d.summary) setAiObs(d);
      }
    } catch {
      // non-fatal telemetry panel
    } finally {
      setLoadingAiObs(false);
    }
  }

  async function handlePruneAiTraces(olderThanDays: number) {
    setPruningAiObs(true);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch(`/api/v1/admin/ai-observability/prune?older_than_days=${olderThanDays}`, {
        method: "DELETE",
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || "Failed pruning traces.");
      setNotice(`Cleared ${d.deleted_count ?? 0} old AI telemetry trace(s) older than ${olderThanDays} days.`);
      await loadAiObservability(aiObsDays);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed pruning traces.");
    } finally {
      setPruningAiObs(false);
    }
  }

  async function handleDeletePlatformSource(filename: string) {
    if (!platformBot) return;
    setDeletingSourceName(filename);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/catalog/${encodeURIComponent(filename)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error("Failed removing knowledge source");
      setBotCatalogSources((prev) => prev.filter((s) => s.filename !== filename));
      setNotice(`Removed "${filename}" from ${platformBot.name}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setDeletingSourceName(null);
    }
  }

  async function handleCreateUser(e: React.FormEvent) {
    e.preventDefault();
    if (newOwnerPhone.replace(/\D/g, "").length < 7) {
      setErrorMsg("A valid WhatsApp phone number is required so WhatsFlow AI can recognize this user.");
      return;
    }
    setCreatingUser(true);
    setNotice("");
    setErrorMsg("");
    try {
      const res = await apiFetch("/api/v1/admin/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: newOwnerEmail.trim(),
          full_name: newOwnerName.trim(),
          phone: newOwnerPhone.trim(),
          password: newOwnerPassword,
          role: newOwnerRole,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed creating user");
      setNewOwnerEmail("");
      setNewOwnerName("");
      setNewOwnerPhone("");
      setNewOwnerPassword("");
      setShowAddUserModal(false);
      setNotice(`Added ${data.user.email} (${data.user.role}) - active immediately.`);
      await refreshSection(["users", "overview"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setCreatingUser(false);
    }
  }

  async function handleApproveUser(user: AdminUser) {
    setErrorMsg("");
    setNotice("");
    setActionUserId(user.id);
    try {
      const res = await apiFetch(`/api/v1/admin/users/${user.id}/approve`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed approving user");
      setNotice(
        user.email_verified === false
          ? `Approved ${user.email} via Super Admin override (email still marked Unconfirmed).`
          : `Approved ${user.email} and emailed activation notice.`
      );
      await refreshSection(["users", "overview"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setActionUserId(null);
    }
  }

  async function handleMarkUserVerified(user: AdminUser) {
    setErrorMsg("");
    setNotice("");
    setActionUserId(user.id);
    try {
      const res = await apiFetch(`/api/v1/admin/users/${user.id}/mark-verified`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed marking email verified");
      setNotice(`Marked ${user.email} as Email Confirmed.`);
      await refreshSection(["users"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setActionUserId(null);
    }
  }

  async function handleSendUserReset(user: AdminUser) {
    setErrorMsg("");
    setNotice("");
    setActionUserId(user.id);
    try {
      const res = await apiFetch(`/api/v1/admin/users/${user.id}/send-reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed sending password reset");
      setNotice(data.message || `Password reset confirmation sent to ${user.email}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reset failed");
    } finally {
      setActionUserId(null);
    }
  }

  async function handleApproveTenant(t: TenantStore) {
    setErrorMsg("");
    setNotice("");
    setTogglingTenantId(t.id);
    try {
      const res = await apiFetch(`/api/v1/admin/tenants/${t.id}/approve`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed approving business");
      setNotice(`Approved "${t.name}" (#${t.store_code}) and activated AI.`);
      await refreshSection(["tenants", "overview"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setTogglingTenantId(null);
    }
  }

  async function handleUpdateHelpRequest(reqId: number, status: "open" | "in_progress" | "resolved", adminNotes?: string) {
    setErrorMsg("");
    setNotice("");
    setUpdatingHelpId(reqId);
    try {
      const res = await apiFetch(`/api/v1/admin/help-requests/${reqId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, admin_notes: adminNotes }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed updating help request");
      setNotice(`Help request #${reqId} marked ${status.replace("_", " ")}.`);
      await refreshSection(["help"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed updating request");
    } finally {
      setUpdatingHelpId(null);
    }
  }

  async function handleCreatePartner(e: React.FormEvent) {
    e.preventDefault();
    if (!partnerName.trim()) return;
    setCreatingPartner(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/admin/partners", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: partnerName.trim(),
          slug: partnerSlugInput.trim() || undefined,
          api_base_url: partnerApiBase.trim() || undefined,
          tenants_sync_url: partnerTenantsUrl.trim() || undefined,
          whatsapp_number: partnerWaNumber.trim() || undefined,
          subscription_plan: newPartnerPlan || "tier_3",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed creating Partner Connector");
      setPartnerName("");
      setPartnerSlugInput("");
      setPartnerApiBase("");
      setPartnerTenantsUrl("");
      setPartnerWaNumber("");
      setRevealedPartnerCreds({
        slug: data.slug,
        name: data.name,
        sync_secret: data.sync_secret,
        endpoints: data.endpoints,
      });
      setNotice(`Registered Partner Connector "${data.name}" (${data.slug}) without any server .env edits.`);
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed creating Partner Connector");
    } finally {
      setCreatingPartner(false);
    }
  }

  async function handlePartnerAction(
    slug: string,
    action: "sync" | "rotate" | "toggle" | "delete" | "approve",
    currentStatus?: "active" | "paused" | "pending_review"
  ) {
    setErrorMsg("");
    setNotice("");
    if (action === "rotate") setRotatingSlug(slug);
    else if (action === "toggle" || action === "approve") setTogglingPartnerSlug(slug);
    else if (action === "delete") setDeletingPartnerSlug(slug);
    else setSyncingPartnerSlug(slug);
    try {
      if (action === "approve") {
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/approve`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Approval failed");
        setNotice(`Business "${data.name}" approved and activated!`);
        await refreshSection(["partners", "overview"]);
      } else if (action === "sync") {
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/sync`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Sync failed");
        setNotice(data.skipped ? data.reason : `Synced ${data.synced ?? 0} workspace(s) from ${slug}.`);
        await refreshSection(["tenants", "partners", "overview"]);
      } else if (action === "rotate") {
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rotate_secret: true }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Rotate failed");
        setRevealedPartnerCreds({ slug: data.slug, name: data.name, sync_secret: data.sync_secret });
        setNotice(`Rotated secret for ${data.name}. Copy the new secret shown above.`);
        await refreshSection(["partners"]);
      } else if (action === "toggle") {
        const nextStatus = currentStatus === "active" ? "paused" : "active";
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: nextStatus }),
        });
        if (!res.ok) throw new Error("Failed updating partner status");
        setNotice(`Partner "${slug}" is now ${nextStatus}.`);
        await refreshSection(["partners"]);
      } else if (action === "delete") {
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}`, { method: "DELETE" });
        if (!res.ok) throw new Error("Failed removing partner");
        setNotice(`Removed Partner Connector "${slug}".`);
        await refreshSection(["partners"]);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Partner action failed");
    } finally {
      if (action === "rotate") setRotatingSlug(null);
      else if (action === "toggle" || action === "approve") setTogglingPartnerSlug(null);
      else if (action === "delete") setDeletingPartnerSlug(null);
      else setSyncingPartnerSlug(null);
    }
  }

  async function handleAssignPartnerOwner(slug: string) {
    const email = (ownerAssignEmails[slug] || "").trim();
    if (!email) return;
    setAssigningOwnerSlug(slug);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/owners`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not assign Business Owner.");
      setOwnerAssignEmails((prev) => ({ ...prev, [slug]: "" }));
      setNotice(`Assigned ${data.full_name || data.email} as Business Owner for ${data.partner_name}.`);
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Assign failed");
    } finally {
      setAssigningOwnerSlug(null);
    }
  }

  async function handleRemovePartnerOwner(slug: string, userId: number) {
    const key = `${slug}:${userId}`;
    setRemovingOwnerKey(key);
    setErrorMsg("");
    try {
      const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/owners/${userId}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error("Failed removing Business Owner.");
      setNotice("Removed Business Owner link.");
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Remove failed");
    } finally {
      setRemovingOwnerKey(null);
    }
  }

  async function handleResetVaultPasscode(slug: string, name: string) {
    setResettingVaultSlug(slug);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/reset-vault-passcode`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed resetting Vault Passcode.");
      setNotice(`Generated new Security Vault Passcode for ${name} and emailed it strictly to ${data.sent_to}.`);
      await refreshSection(["partners"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reset failed");
    } finally {
      setResettingVaultSlug(null);
    }
  }

  async function handleSavePrimaryOwnerModal(e: React.FormEvent) {
    e.preventDefault();
    if (!primaryOwnerModal || !primaryOwnerModal.newEmail.trim()) return;
    setSavingPartnerModal(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/admin/partners/${encodeURIComponent(primaryOwnerModal.slug)}/primary-owner`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: primaryOwnerModal.newEmail.trim(),
            full_name: primaryOwnerModal.fullName.trim() || undefined,
            update_existing_email: primaryOwnerModal.updateExistingEmail,
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not update Primary Owner.");
      setNotice(`Primary Owner for ${primaryOwnerModal.name} updated to ${data.full_name || data.email} (${data.email}).`);
      setPrimaryOwnerModal(null);
      await refreshSection(["partners", "users"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Primary Owner update failed");
    } finally {
      setSavingPartnerModal(false);
    }
  }

  async function handleSendPartnerNotice(e: React.FormEvent) {
    e.preventDefault();
    if (!notifyOwnerModal || !notifyOwnerModal.subject.trim() || !notifyOwnerModal.message.trim()) return;
    setSavingPartnerModal(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(
        `/api/v1/admin/partners/${encodeURIComponent(notifyOwnerModal.slug)}/notify-owner`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            subject: notifyOwnerModal.subject.trim(),
            message: notifyOwnerModal.message.trim(),
          }),
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not notify Business Owner.");
      setNotice(`Notice emailed to Primary Business Owner (${data.sent_to}).`);
      setNotifyOwnerModal(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Notification failed");
    } finally {
      setSavingPartnerModal(false);
    }
  }

  async function handleQuickTenantPatch(
    bizId: number,
    patch: Partial<{
      name: string;
      owner_user_id: number | null;
      plan_tier: string;
      ai_enabled: boolean;
      status: string;
      store_code: string;
      monthly_message_limit: number;
    }>
  ) {
    setErrorMsg("");
    setNotice("");
    setTogglingTenantId(bizId);
    try {
      const res = await apiFetch(`/api/v1/admin/tenants/${bizId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating tenant");
      setTenants((prev) =>
        prev.map((row) =>
          row.id === bizId
            ? {
                ...row,
                name: data.name ?? row.name,
                store_code: data.store_code ?? row.store_code,
                plan_tier: data.plan_tier ?? row.plan_tier,
                ai_enabled: typeof data.ai_enabled === "boolean" ? data.ai_enabled : row.ai_enabled,
                status: data.status ?? row.status,
              }
            : row
        )
      );
      setNotice(`Updated store "${data.name}" (${data.status}).`);
      setEditingTenant(null);
      await refreshSection(["tenants", "overview"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setTogglingTenantId(null);
    }
  }

  function getUserStores(u: AdminUser): OwnedStoreSummary[] {
    if (u.owned_stores && u.owned_stores.length > 0) {
      return u.owned_stores;
    }
    return tenants
      .filter((t) => t.owner_user_id === u.id)
      .map((t) => ({
        id: t.id,
        name: t.name,
        store_code: t.store_code,
        plan_tier: t.plan_tier,
        status: t.status,
        ai_enabled: t.ai_enabled,
      }));
  }

  function formatCreatedDate(iso: string | null): string {
    if (!iso) return "Unknown date";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return "Unknown date";
    return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  }

  function openEditUserModal(u: AdminUser) {
    setOpenUserMenu(null);
    setEditingUser({
      id: u.id,
      full_name: u.full_name || "",
      email: u.email,
      phone: u.phone || "",
      role: u.role || "store_owner",
      status: u.status || "active",
      email_verified: u.email_verified !== false,
      allowed_store_limit: u.allowed_store_limit || 1,
      new_password: "",
      created_at: u.created_at,
    });
  }

  function openUserActionsMenu(u: AdminUser, btn: HTMLButtonElement) {
    if (openUserMenu?.user.id === u.id) {
      setOpenUserMenu(null);
      return;
    }
    const pos = computeViewportDropdownPosition(btn.getBoundingClientRect(), {
      preferredWidth: 224,
      estimatedHeight: 260,
      gap: 6,
    });
    setOpenUserMenu({
      user: u,
      pos,
    });
  }

  async function handleToggleBulkOwnerNotifications(enable: boolean) {
    setErrorMsg("");
    setNotice("");
    setTogglingBulkNotifs(true);
    try {
      const res = await apiFetch("/api/v1/admin/users/bulk-notifications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: enable }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed updating owner email notifications");
      setNotice(
        data.message ||
          (enable
            ? "Owner email notifications turned ON."
            : "Owner email notifications turned OFF.")
      );
      await refreshSection(["users"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed toggling notifications");
    } finally {
      setTogglingBulkNotifs(false);
    }
  }

  async function handleSaveMyAiTone() {
    setErrorMsg("");
    setNotice("");
    setSavingMyTone(true);
    try {
      const res = await apiFetch("/api/v1/account/ai-tone", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preferred_ai_tone: myAiTone }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not update WhatsApp AI tone.");
      setAuthStatus((prev) =>
        prev?.user ? { ...prev, user: { ...prev.user, preferred_ai_tone: myAiTone } } : prev
      );
      setNotice("Saved your Super Admin WhatsApp AI tone.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed saving AI tone.");
    } finally {
      setSavingMyTone(false);
    }
  }

  async function handleUpdateUserPatch(
    userId: number,
    patch: Partial<{
      email: string;
      full_name: string;
      phone: string;
      status: string;
      email_verified: boolean;
      allowed_store_limit: number;
      role: string;
      password: string;
    }>
  ) {
    setErrorMsg("");
    setNotice("");
    setActionUserId(userId);
    try {
      const res = await apiFetch(`/api/v1/admin/users/${userId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating user");
      setNotice(`Updated ${data.email}.`);
      setEditingUser(null);
      await refreshSection(["users", "overview"]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setActionUserId(null);
    }
  }

  if (checkingAuth) {
    return (
      <div className="relative min-h-screen bg-gray-50 dark:bg-slate-950 overflow-hidden">
        {/* Blurred admin app backdrop preview during initial full page load */}
        <div
          aria-hidden="true"
          className="filter blur-[4px] opacity-60 pointer-events-none select-none min-h-screen"
        >
          <div className="bg-white dark:bg-slate-900 border-b border-gray-200 dark:border-slate-800 px-6 py-4 flex items-center justify-between">
            <div className="space-y-1.5">
              <div className="h-2.5 w-28 rounded bg-indigo-200 dark:bg-indigo-900" />
              <div className="h-5 w-64 rounded-lg bg-slate-200 dark:bg-slate-800" />
            </div>
            <div className="flex items-center gap-2.5">
              <div className="h-8 w-36 rounded-xl bg-emerald-200 dark:bg-emerald-900" />
              <div className="h-9 w-9 rounded-full bg-slate-200 dark:bg-slate-800" />
            </div>
          </div>
          <div className="max-w-6xl mx-auto p-6 space-y-5">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              {[1, 2, 3, 4, 5].map((n) => (
                <div key={n} className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2">
                  <div className="h-3 w-20 rounded bg-slate-200 dark:bg-slate-800" />
                  <div className="h-6 w-12 rounded bg-slate-300 dark:bg-slate-700" />
                </div>
              ))}
            </div>
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-3">
              <div className="h-4 w-48 rounded bg-slate-200 dark:bg-slate-800" />
              <div className="h-10 w-full rounded-xl bg-slate-100 dark:bg-slate-800/70" />
              <div className="h-10 w-full rounded-xl bg-slate-100 dark:bg-slate-800/70" />
              <div className="h-10 w-full rounded-xl bg-slate-100 dark:bg-slate-800/70" />
            </div>
          </div>
        </div>

        {/* Frosted glass centered status card */}
        <div className="fixed inset-0 flex items-center justify-center p-4 bg-white/40 dark:bg-slate-900/45 backdrop-blur-md">
          <div className="bg-white/95 dark:bg-slate-900/95 backdrop-blur-md border border-gray-200/80 dark:border-slate-700/80 rounded-3xl shadow-2xl px-7 py-6 flex flex-col items-center text-center max-w-xs w-full">
            <Spinner size="lg" className="text-indigo-600 dark:text-indigo-400" />
            <p className="text-sm font-extrabold text-gray-900 dark:text-white mt-3.5">
              Loading WhatsFlow AI Admin Console...
            </p>
            <p className="text-xs text-gray-500 dark:text-slate-300 mt-1">
              Preparing platform controls and workspace directory.
            </p>
          </div>
        </div>
      </div>
    );
  }

  if (!authenticated) {
    if (!showPasscodeFallback) {
      return (
        <div className="relative">
          <LockScreen
            authStatus={authStatus}
            onUnlocked={async () => {
              await loadAdminData();
            }}
          />
          <div className="fixed bottom-4 right-4 z-50">
            <button
              type="button"
              onClick={() => {
                setAuthMode("passcode");
                setShowPasscodeFallback(true);
              }}
              className="px-3 py-1.5 rounded-xl bg-slate-900/90 hover:bg-slate-800 text-slate-300 border border-slate-700 text-[11px] font-bold shadow-lg cursor-pointer"
            >
              Server Passcode Login
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-50 via-indigo-50/40 to-emerald-50/30 dark:from-slate-950 dark:via-slate-900 dark:to-slate-950 text-gray-900 dark:text-white flex items-center justify-center p-4">
        <div className="w-full max-w-md bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-800 rounded-3xl p-6 sm:p-7 space-y-5 shadow-2xl">
          <div>
            <span className="inline-block text-[10px] font-extrabold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-500/20 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-500/40 mb-2">
              WhatsFlow Platform Control
            </span>
            <h1 className="text-xl font-black text-gray-900 dark:text-white">Super Admin &amp; Developer Console</h1>
            <p className="text-xs text-gray-500 dark:text-slate-400 mt-1">
              Manage WhatsFlow AI workspaces, onboard businesses across any industry, and oversee connectors.
            </p>
          </div>

          <div className="grid grid-cols-3 bg-gray-100 dark:bg-slate-800 rounded-xl p-1 text-[11px] font-bold">
            {[
              { id: "signin" as const, label: "Admin Sign In" },
              { id: "bootstrap" as const, label: "First-Time Setup" },
              { id: "passcode" as const, label: "Passcode" },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  setAuthMode(t.id);
                  setAuthError("");
                }}
                className={`py-1.5 px-2 rounded-lg cursor-pointer transition ${
                  authMode === t.id ? "bg-white dark:bg-slate-950 text-indigo-700 dark:text-indigo-300 shadow-xs" : "text-gray-600 dark:text-slate-300"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <form onSubmit={handleAdminAuth} className="space-y-3">
            {authMode === "passcode" ? (
              <div>
                <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Owner / Admin Passcode</label>
                <PasswordInput
                  preventAutofill
                  name="admin_server_passcode"
                  required
                  value={passcodeInput}
                  onChange={(e) => setPasscodeInput(e.target.value)}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-gray-900 dark:text-white"
                  placeholder="Enter server passcode..."
                />
              </div>
            ) : (
              <>
                {authMode === "bootstrap" && (
                  <>
                    <div>
                      <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Server Bootstrap Passcode</label>
                      <PasswordInput
                        preventAutofill
                        name="admin_bootstrap_passcode"
                        required
                        value={bootstrapPasscode}
                        onChange={(e) => setBootstrapPasscode(e.target.value)}
                        className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-gray-900 dark:text-white"
                        placeholder="Server OWNER_PASSCODE"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Full Name</label>
                        <input
                          type="text"
                          required
                          value={bootstrapName}
                          onChange={(e) => setBootstrapName(e.target.value)}
                          className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-white"
                          placeholder="Platform Owner"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Role</label>
                        <select
                          value={bootstrapRole}
                          onChange={(e) => setBootstrapRole(e.target.value as "super_admin" | "developer")}
                          className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-sm text-gray-900 dark:text-white"
                        >
                          <option value="super_admin">Super Admin</option>
                          <option value="developer">Developer</option>
                        </select>
                      </div>
                    </div>
                  </>
                )}
                <div>
                  <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Admin / Developer Email</label>
                  <input
                    type="email"
                    required
                    value={loginEmail}
                    onChange={(e) => setLoginEmail(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-gray-900 dark:text-white"
                    placeholder="admin@whatsflow.ai"
                  />
                </div>
                <div>
                  <label className="block text-xs font-bold text-gray-700 dark:text-slate-200 mb-1">Password</label>
                  <PasswordInput
                    required
                    minLength={authMode === "bootstrap" ? 8 : 1}
                    value={loginPassword}
                    onChange={(e) => setLoginPassword(e.target.value)}
                    placeholder={authMode === "bootstrap" ? "Password (min 8 chars)" : "Enter password"}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-gray-900 dark:text-white"
                  />
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={authBusy}
              className="w-full py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-extrabold text-sm cursor-pointer disabled:opacity-60"
            >
              <ButtonLoader
                busy={authBusy}
                busyText="Authenticating..."
                idleText={authMode === "bootstrap" ? "Create Super Admin" : "Enter Admin Console"}
              />
            </button>
            <button
              type="button"
              onClick={() => setShowPasscodeFallback(false)}
              className="w-full py-2 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 text-gray-700 dark:text-slate-200 font-bold text-xs cursor-pointer"
            >
              Use Standard Email Login &amp; Password Reset
            </button>
            <div className="text-center pt-1">
              <a href="/" className="text-xs text-gray-500 dark:text-slate-400 hover:text-gray-900 dark:hover:text-white">
                &larr; Back to Store Owner Portal
              </a>
            </div>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-slate-950 text-gray-900 dark:text-white">
      <header className="bg-white dark:bg-slate-900 border-b border-gray-200 dark:border-slate-800 px-4 sm:px-6 py-3.5">
        <div className="max-w-6xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <div>
            <span className="text-[10px] font-extrabold uppercase tracking-wider text-indigo-600 dark:text-indigo-300">
              WhatsFlow Multi-Tenant SaaS
            </span>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-black">WhatsFlow AI Super Admin &amp; Developer Console</h1>
              {refreshingData && (
                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40">
                  <span className="w-2.5 h-2.5 rounded-full border-2 border-indigo-600 border-t-transparent animate-spin" />
                  Syncing...
                </span>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            {authStatus?.is_business_owner && (
              <button
                type="button"
                onClick={() => {
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: "Switch to Business Owner Console?",
                    message: "Leave Super Admin Console and open your Business Owner Console?",
                    confirmLabel: "Open Business Console",
                    tone: "indigo",
                    onConfirm: async () => {
                      window.location.href = "/business";
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-bold cursor-pointer"
              >
                Business Owner Console
              </button>
            )}
            {myStores.length > 1 ? (
              <select
                value=""
                aria-label="Switch to one of my stores"
                onChange={(e) => {
                  const pickedId = Number(e.target.value);
                  if (!pickedId) return;
                  const picked = myStores.find((s) => s.id === pickedId);
                  if (!picked) return;
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: `Open "${picked.name}"?`,
                    message: `Leave Super Admin Console and open ${picked.name}?`,
                    confirmLabel: "Open Store",
                    tone: "emerald",
                    onConfirm: async () => {
                      window.location.href = `/?biz=${picked.id}`;
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer max-w-[230px]"
              >
                <option value="">My Stores ({myStores.length}) ▾</option>
                {myStores.map((s) => (
                  <option key={s.id} value={s.id} className="bg-white text-gray-900">
                    {s.name}{s.store_code ? ` (#${s.store_code})` : ""}
                  </option>
                ))}
              </select>
            ) : (
              <button
                type="button"
                onClick={() => {
                  const targetUrl = myStores.length > 0 ? `/?biz=${myStores[0].id}` : "/";
                  const targetName = myStores.length > 0 ? myStores[0].name : "Store Owner Dashboard";
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: "Switch to Store Dashboard?",
                    message: `Leave Super Admin Console and open ${targetName}?`,
                    confirmLabel: "Switch to Store",
                    tone: "emerald",
                    onConfirm: async () => {
                      window.location.href = targetUrl;
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
              >
                {myStores.length > 0 ? `My Store (${myStores[0].name})` : "My Store Dashboard"}
              </button>
            )}
            {(authStatus?.is_business_owner || myBusinesses.length > 0) && (
              <button
                type="button"
                onClick={() => {
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: "Switch to My Business Portal?",
                    message:
                      myBusinesses.length > 0
                        ? `Leave Super Admin Console and manage ${myBusinesses[0].name}?`
                        : "Leave Super Admin Console and open your Business Owner Portal?",
                    confirmLabel: "Open My Business",
                    tone: "indigo",
                    onConfirm: async () => {
                      window.location.href = "/business";
                    },
                  });
                }}
                className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold cursor-pointer"
              >
                {myBusinesses.length > 0 ? `My Business (${myBusinesses[0].name})` : "My Business Portal"}
              </button>
            )}
            <UserProfileMenu
              fullName={authStatus?.user?.full_name}
              email={authStatus?.user?.email}
              role={authStatus?.user?.role || "super_admin"}
              avatarUrl={authStatus?.user?.avatar_url}
              isSuperAdmin={true}
              isBusinessOwner={Boolean(authStatus?.is_business_owner)}
              onOpenAccount={() => setShowAccountModal(true)}
              onSwitchToBusiness={
                authStatus?.is_business_owner
                  ? () => {
                      setAdminConfirmNotes("");
                      setAdminConfirm({
                        title: "Switch to Business Owner Console?",
                        message: "Leave Super Admin Console and open your Business Owner Console?",
                        confirmLabel: "Open Business Console",
                        tone: "indigo",
                        onConfirm: async () => {
                          window.location.href = "/business";
                        },
                      });
                    }
                  : undefined
              }
              onSwitchToOwner={() => {
                const targetUrl = myStores.length > 0 ? `/?biz=${myStores[0].id}` : "/";
                const targetName = myStores.length > 0 ? myStores[0].name : "Store Owner Dashboard";
                setAdminConfirmNotes("");
                setAdminConfirm({
                  title: "Switch to Store Dashboard?",
                  message: `Leave Super Admin Console and open ${targetName}?`,
                  confirmLabel: "Switch to Store",
                  tone: "emerald",
                  onConfirm: async () => {
                    window.location.href = targetUrl;
                  },
                });
              }}
              switchToOwnerLabel={myStores.length > 0 ? `Switch to ${myStores[0].name}` : "Switch to Store Portal"}
              onSignOut={() => {
                setAdminConfirmNotes("");
                setAdminConfirm({
                  title: "Sign Out of Super Admin Console?",
                  message: "Are you sure you want to sign out of your Super Admin session?",
                  confirmLabel: "Yes, Sign Out",
                  tone: "rose",
                  onConfirm: async () => {
                    clearOwnerToken();
                    setAuthenticated(false);
                    setAuthStatus(null);
                    setStats(null);
                    setTenants([]);
                    setUsers([]);
                    setPartners([]);
                    setHelpRequests([]);
                    setMyStores([]);
                    if (typeof window !== "undefined") {
                      window.location.replace("/");
                    }
                  },
                });
              }}
            />
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto p-4 sm:p-6 space-y-5">
        {stats && (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
            {[
              { label: "Client Workspaces", val: stats.total_stores },
              { label: "AI Active", val: stats.active_ai_stores },
              { label: "Locked / Paused", val: stats.locked_stores },
              { label: "Business Owners", val: stats.store_owners_count },
              { label: "Messages (Month)", val: stats.messages_this_month },
            ].map((c) => (
              <div key={c.label} className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
                <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">{c.label}</div>
                <div className="text-xl font-black mt-0.5">{c.val}</div>
              </div>
            ))}
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          {[
            { id: "platform" as const, label: "Platform General AI", badge: 0 },
            {
              id: "partners" as const,
              label: `Businesses (${partners.length})`,
              badge: partners.filter((p) => p.status === "pending_review" || p.vault_reset_requested).length,
            },
            { id: "tenants" as const, label: `Stores (${tenants.length})`, badge: tenantCounts.pending_approval },
            { id: "owners" as const, label: `Users & Signups (${users.length})`, badge: userCounts.pending_review },
            { id: "help" as const, label: `Setup Help (${helpRequests.length})`, badge: helpCounts.open },
            { id: "messages" as const, label: "Message Log", badge: 0 },
            { id: "roles" as const, label: "Roles & Permissions", badge: 0 },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-4 py-2 rounded-xl text-xs font-extrabold cursor-pointer transition inline-flex items-center gap-2 ${
                activeTab === t.id
                  ? "bg-indigo-600 text-white shadow-sm"
                  : "bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-800 text-gray-700 dark:text-slate-200 hover:border-indigo-300"
              }`}
            >
              <span>{t.label}</span>
              {t.badge > 0 && (
                <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-amber-400 text-amber-950">
                  {t.badge}
                </span>
              )}
            </button>
          ))}
        </div>

        {/* TAB 2: ALL BUSINESS WORKSPACES */}
        {activeTab === "tenants" && (
          <div className="space-y-4">
            {partners.some((p) => p.status === "active" && (p.tenants_sync_url || p.api_base_url)) && (
              <div className="bg-indigo-50/80 dark:bg-indigo-950/30 rounded-2xl border border-indigo-200 dark:border-indigo-900/60 p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs text-indigo-950 dark:text-indigo-100 font-semibold">
                  Connected SaaS Platforms: pull latest stores, plans, owner phones, and privacy toggles into WhatsFlow.
                </div>
                <div className="flex flex-wrap gap-2">
                  {partners
                    .filter((p) => p.status === "active" && (p.tenants_sync_url || p.api_base_url))
                    .map((p) => (
                      <button
                        key={p.slug}
                        type="button"
                        disabled={syncingPartnerSlug === p.slug}
                        onClick={() => void handlePartnerAction(p.slug, "sync")}
                        className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                      >
                        <ButtonLoader
                          busy={syncingPartnerSlug === p.slug}
                          busyText={`Syncing ${p.name}...`}
                          idleText={`Sync Stores (${p.name})`}
                        />
                      </button>
                    ))}
                </div>
              </div>
            )}

            {/* Search + Interactive Status Filter Chips */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                <input
                  value={tenantSearch}
                  onChange={(e) => {
                    setTenantSearch(e.target.value);
                    setTenantPage(1);
                  }}
                  placeholder="Search stores by name, #code, owner email, or industry..."
                  className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2 text-xs text-gray-900 dark:text-white"
                />
                <div className="flex items-center gap-2 shrink-0">
                  <SectionSyncBadge busy={loadingTenants && tenants.length > 0} label="Updating stores..." />
                  <button
                    type="button"
                    disabled={filteredTenants.length === 0}
                    onClick={() =>
                      setExportDataset({
                        title: "Registered Stores Directory",
                        subtitle: "Stores grouped under registered WhatsFlow Businesses",
                        filenameBase: "whatsflow_admin_stores",
                        sheetName: "Stores",
                        rows: filteredTenants,
                        columns: [
                          { header: "ID", accessor: (t: TenantStore) => `#${t.id}`, width: 6 },
                          { header: "Store Name", accessor: (t: TenantStore) => t.name, width: 22 },
                          { header: "Store Code", accessor: (t: TenantStore) => `#${t.store_code}`, width: 15 },
                          { header: "Business", accessor: (t: TenantStore) => (t.partner_slug || "").toUpperCase(), width: 14 },
                          { header: "Industry", accessor: (t: TenantStore) => t.industry || "", width: 14 },
                          { header: "Owner Name", accessor: (t: TenantStore) => t.owner_name || "Unclaimed", width: 18 },
                          { header: "Owner Email", accessor: (t: TenantStore) => t.owner_email || "", width: 22 },
                          { header: "Plan", accessor: (t: TenantStore) => t.plan_tier, width: 12 },
                          { header: "Status", accessor: (t: TenantStore) => t.status, width: 14 },
                          { header: "AI Active", accessor: (t: TenantStore) => t.ai_enabled, width: 10 },
                          { header: "Directory", accessor: (t: TenantStore) => (t.directory_visible ? "Public" : "Private"), width: 10 },
                          { header: "Messages (Mo)", accessor: (t: TenantStore) => t.messages_this_month, width: 12 },
                          { header: "Staff", accessor: (t: TenantStore) => t.staff_count, width: 8 },
                        ],
                      })
                    }
                    className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40 whitespace-nowrap"
                  >
                    Export
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {[
                  { id: "all" as const, label: "All", count: tenantCounts.all, activeCls: "bg-slate-900 text-white ring-2 ring-slate-400", idleCls: "bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-slate-700" },
                  { id: "pending_approval" as const, label: "Pending Approval", count: tenantCounts.pending_approval, activeCls: "bg-amber-500 text-white ring-2 ring-amber-300", idleCls: "bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-200 border-amber-200 dark:border-amber-500/40" },
                  { id: "escalated" as const, label: "Escalated", count: tenantCounts.escalated, activeCls: "bg-rose-600 text-white ring-2 ring-rose-300", idleCls: "bg-rose-50 dark:bg-rose-950/50 text-rose-800 dark:text-rose-200 border-rose-200 dark:border-rose-500/40" },
                  { id: "active" as const, label: "Active", count: tenantCounts.active, activeCls: "bg-emerald-600 text-white ring-2 ring-emerald-300", idleCls: "bg-emerald-50 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-200 border-emerald-200 dark:border-emerald-500/40" },
                  { id: "paused" as const, label: "Paused / Locked", count: tenantCounts.paused, activeCls: "bg-purple-600 text-white ring-2 ring-purple-300", idleCls: "bg-purple-50 dark:bg-purple-950/50 text-purple-800 dark:text-purple-200 border-purple-200 dark:border-purple-500/40" },
                ].map((chip) => {
                  const isActive = tenantFilter === chip.id;
                  return (
                    <button
                      key={chip.id}
                      type="button"
                      onClick={() => {
                        setTenantFilter(chip.id);
                        setTenantPage(1);
                      }}
                      className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-extrabold border transition-all cursor-pointer ${
                        isActive ? `${chip.activeCls} scale-[1.03] shadow-sm border-transparent` : `${chip.idleCls} hover:opacity-90`
                      }`}
                    >
                      <span>{chip.label}</span>
                      <span className={`px-1.5 py-0.2 rounded-full text-[10px] ${isActive ? "bg-white/25 text-white" : "bg-black/10 dark:bg-white/10"}`}>
                        {chip.count}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Mobile (< 768px): 3-Tier Cards */}
            <div className="block md:hidden space-y-3">
              {loadingTenants && tenants.length === 0 ? (
                <CardGridSkeleton count={3} label="Loading registered businesses..." />
              ) : paginatedTenants.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500">
                  No businesses match this filter.
                </div>
              ) : (
                paginatedTenants.map((t) => {
                  const isSyncedPartner = Boolean(t.external_store_id);
                  const badge: MobileCardBadge =
                    t.status === "pending_approval"
                      ? { label: t.approval_escalated ? "Escalated Review" : "Pending Approval", variant: "amber" }
                      : t.status !== "active"
                      ? { label: "Suspended", variant: "red" }
                      : t.ai_enabled
                      ? { label: "AI Active", variant: "emerald" }
                      : { label: isSyncedPartner ? "Plan Locked" : "AI Disabled", variant: "purple" };
                  return (
                    <ResponsiveMobileCard
                      key={t.id}
                      avatar={<span className="text-xs font-black">#{t.id}</span>}
                      title={t.name}
                      subtitle={`#${t.store_code}${t.industry ? ` · ${t.industry}` : ""}`}
                      badge={badge}
                      rows={[
                        { label: "Owner", value: t.owner_name || t.owner_email || "Unclaimed" },
                        { label: "Plan / Source", value: `${t.plan_tier} (${t.partner_slug || "Business"})` },
                        { label: "Usage (Month)", value: `${t.messages_this_month} msgs · ${t.staff_count} staff` },
                      ]}
                      extraActions={[
                        ...(t.status === "pending_approval"
                          ? [
                              {
                                label: "Approve Now",
                                variant: "primary" as const,
                                onClick: () => {
                                  setAdminConfirmNotes("");
                                  setAdminConfirm({
                                    title: `Approve "${t.name}"?`,
                                    message: `Activate "${t.name}" (#${t.store_code}), enable AI, and notify the owner by email?`,
                                    confirmLabel: "Approve Business",
                                    tone: "emerald",
                                    onConfirm: async () => handleApproveTenant(t),
                                  });
                                },
                              },
                            ]
                          : []),
                        {
                          label: "Open Store",
                          variant: "secondary" as const,
                          disabled: !canOpenAnyStore,
                          onClick: () => {
                            if (!canOpenAnyStore) return;
                            setAdminConfirmNotes("");
                            setAdminConfirm({
                              title: `Open "${t.name}"?`,
                              message: `Leave Super Admin Console and open ${t.name} (#${t.store_code}) dashboard?`,
                              confirmLabel: "Open Store",
                              tone: "indigo",
                              onConfirm: async () => {
                                window.location.href = `/?biz=${t.id}`;
                              },
                            });
                          },
                        },
                        {
                          label: "Edit",
                          variant: "secondary" as const,
                          onClick: () => setEditingTenant(t),
                        },
                        {
                          label: t.status === "active" ? "Pause" : "Resume",
                          variant: "warning" as const,
                          onClick: () => {
                            const pausing = t.status === "active";
                            setAdminConfirmNotes("");
                            setAdminConfirm({
                              title: pausing ? `Pause / Suspend "${t.name}"?` : `Resume "${t.name}"?`,
                              message: pausing
                                ? `Suspending "${t.name}" will pause AI customer replies and lock owner workspace access until resumed.`
                                : `Restore active status for "${t.name}" (#${t.store_code})?`,
                              confirmLabel: pausing ? "Yes, Pause" : "Yes, Resume",
                              tone: pausing ? "rose" : "emerald",
                              onConfirm: async () =>
                                handleQuickTenantPatch(t.id, {
                                  status: pausing ? "suspended" : "active",
                                }),
                            });
                          },
                        },
                      ]}
                    />
                  );
                })
              )}
              <div className="rounded-2xl overflow-hidden border border-gray-200 dark:border-slate-800">
                <Pagination
                  currentPage={tenantPage}
                  totalItems={filteredTenants.length}
                  pageSize={tenantPageSize}
                  onPageChange={setTenantPage}
                  onPageSizeChange={(sz) => {
                    setTenantPageSize(sz);
                    setTenantPage(1);
                  }}
                  itemName="businesses"
                />
              </div>
            </div>

            {/* Desktop (>= 768px): Stores Grouped by Parent Business (Collapsible) */}
            <div className="hidden md:block space-y-3">
              {loadingTenants && tenants.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
                  <TableSectionSkeleton rows={5} cols={7} label="Loading registered stores..." />
                </div>
              ) : groupedFilteredTenants.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-8 text-center text-xs text-gray-500">
                  No stores match this filter.
                </div>
              ) : (
                <>
                  <div className="flex items-center justify-between gap-2 px-1">
                    <div className="text-[11px] font-bold text-gray-500 dark:text-slate-400">
                      Showing {filteredTenants.length} store(s) grouped under {groupedFilteredTenants.length} business group(s). Click any business header to expand or collapse its stores.
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          const allOpen: Record<string, boolean> = {};
                          for (const g of groupedFilteredTenants) allOpen[g.key] = true;
                          setExpandedStoreGroups(allOpen);
                        }}
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 text-[11px] font-bold cursor-pointer"
                      >
                        Expand All
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          const allClosed: Record<string, boolean> = {};
                          for (const g of groupedFilteredTenants) allClosed[g.key] = false;
                          setExpandedStoreGroups(allClosed);
                        }}
                        className="px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 text-[11px] font-bold cursor-pointer"
                      >
                        Collapse All
                      </button>
                    </div>
                  </div>
                  {groupedFilteredTenants.map((grp) => {
                    const isExpanded =
                      expandedStoreGroups[grp.key] !== undefined
                        ? expandedStoreGroups[grp.key]
                        : Boolean(tenantSearch.trim() || tenantFilter !== "all");
                    return (
                      <div
                        key={grp.key}
                        className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedStoreGroups((prev) => ({
                              ...prev,
                              [grp.key]: !isExpanded,
                            }))
                          }
                          className="w-full px-4 py-3 bg-gray-50 dark:bg-slate-800/80 hover:bg-gray-100 dark:hover:bg-slate-800 flex items-center justify-between gap-3 text-left cursor-pointer"
                        >
                          <div className="flex items-center gap-2.5">
                            <span className="text-xs font-black text-indigo-600 dark:text-indigo-400">
                              {isExpanded ? "▼" : "▶"}
                            </span>
                            <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                              {grp.businessName}
                            </span>
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                              Business
                            </span>
                            <span className="px-2 py-0.5 rounded-full bg-slate-200/80 dark:bg-slate-700 text-[10px] font-bold text-slate-700 dark:text-slate-200">
                              {grp.stores.length} store(s)
                            </span>
                          </div>
                          <span className="text-[11px] font-bold text-indigo-600 dark:text-indigo-400">
                            {isExpanded ? "Collapse" : "Show Stores"}
                          </span>
                        </button>
                        {isExpanded && (
                          <div className="overflow-x-auto border-t border-gray-200 dark:border-slate-800">
                            <table className="w-full text-left text-xs">
                              <thead className="bg-gray-50/70 dark:bg-slate-800/50 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                                <tr>
                                  <th className="p-3">Store &amp; #Code</th>
                                  <th className="p-3">Owner</th>
                                  <th className="p-3">Business / Plan</th>
                                  <th className="p-3">Approval &amp; AI Status</th>
                                  <th className="p-3">Directory</th>
                                  <th className="p-3">Usage (Mo)</th>
                                  <th className="p-3">Actions</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                                {grp.stores.map((t) => {
                                  const isSyncedPartner = Boolean(t.external_store_id || t.partner_slug);
                                  const partnerBadge = grp.businessName;
                                  return (
                                    <tr key={t.id} className={t.status === "pending_approval" ? "bg-amber-50/40 dark:bg-amber-950/15" : ""}>
                                      <td className="p-3">
                                        <div className="font-bold text-gray-900 dark:text-white flex items-center gap-1.5 flex-wrap">
                                          <span>#{t.id} {t.name}</span>
                                          {t.is_claimed_by_me && (
                                            <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-700/50">
                                              My Store
                                            </span>
                                          )}
                                          {t.approval_escalated && t.status === "pending_approval" && (
                                            <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-rose-100 text-rose-800 border border-rose-200">
                                              Escalated
                                            </span>
                                          )}
                                        </div>
                                        <div className="text-[11px] text-gray-500 font-mono">
                                          Code: #{t.store_code} {t.industry ? `| ${t.industry}` : ""} {t.external_store_id ? `| ${t.partner_slug || "partner"} #${t.external_store_id}` : ""}
                                        </div>
                                      </td>
                                      <td className="p-3">
                                        <div>{t.owner_name || "Unclaimed"}</div>
                                        <div className="text-[11px] text-gray-500">{t.owner_email || "Not linked yet"}</div>
                                      </td>
                                      <td className="p-3">
                                        <div className="flex flex-wrap items-center gap-1">
                                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                                            {partnerBadge}
                                          </span>
                                          <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 uppercase text-[10px] font-bold">
                                            {t.plan_tier}
                                          </span>
                                        </div>
                                      </td>
                                      <td className="p-3">
                                        <span
                                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border ${
                                            t.status === "pending_approval"
                                              ? "bg-amber-100 text-amber-900 border-amber-300 dark:bg-amber-950/60 dark:text-amber-200 dark:border-amber-500/40"
                                              : t.status !== "active"
                                              ? "bg-rose-100 text-rose-800 border-rose-200 dark:bg-rose-950/60 dark:text-rose-200 dark:border-rose-500/40"
                                              : t.ai_enabled
                                              ? "bg-emerald-100 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-200 dark:border-emerald-500/40"
                                              : "bg-purple-100 text-purple-800 border-purple-200 dark:bg-purple-950/60 dark:text-purple-200 dark:border-purple-500/40"
                                          }`}
                                        >
                                          {t.status === "pending_approval" && (
                                            <span className="w-1.5 h-1.5 rounded-full bg-amber-600 animate-pulse" />
                                          )}
                                          {t.status === "pending_approval"
                                            ? "Pending Approval"
                                            : t.status !== "active"
                                            ? "Suspended"
                                            : t.ai_enabled
                                            ? "AI Active"
                                            : isSyncedPartner
                                            ? "Plan Locked"
                                            : "AI Disabled"}
                                        </span>
                                      </td>
                                      <td className="p-3">
                                        {!isSyncedPartner ? (
                                          <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                            Widget / Direct
                                          </span>
                                        ) : (
                                          <span
                                            className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${
                                              t.directory_visible !== false
                                                ? "bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-200"
                                                : "bg-gray-100 text-gray-700 dark:bg-slate-800 dark:text-slate-300"
                                            }`}
                                          >
                                            {t.directory_visible !== false ? "Public" : "Hidden (Privacy)"}
                                          </span>
                                        )}
                                      </td>
                                      <td className="p-3">
                                        <div>{t.messages_this_month} msgs</div>
                                        <div className="text-[11px] text-gray-500">{t.staff_count} staff</div>
                                      </td>
                                      <td className="p-3">
                                        <div className="flex flex-wrap gap-1.5">
                                          {t.status === "pending_approval" && (
                                            <button
                                              type="button"
                                              disabled={togglingTenantId === t.id}
                                              onClick={() => {
                                                setAdminConfirmNotes("");
                                                setAdminConfirm({
                                                  title: `Approve "${t.name}"?`,
                                                  message: `Activate "${t.name}" (#${t.store_code}), enable AI, and notify the owner by email?`,
                                                  confirmLabel: "Approve Store",
                                                  tone: "emerald",
                                                  onConfirm: async () => handleApproveTenant(t),
                                                });
                                              }}
                                              className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-extrabold cursor-pointer disabled:opacity-50"
                                            >
                                              Approve Now
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            disabled={!canOpenAnyStore}
                                            title={
                                              !canOpenAnyStore
                                                ? "Disabled in Super Admin Roles & Permissions (enable there when needed)"
                                                : `Open ${t.name} workspace`
                                            }
                                            onClick={() => {
                                              if (!canOpenAnyStore) return;
                                              setAdminConfirmNotes("");
                                              setAdminConfirm({
                                                title: `Open "${t.name}"?`,
                                                message: `Leave Super Admin Console and open ${t.name} (#${t.store_code}) dashboard?`,
                                                confirmLabel: "Open Store",
                                                tone: "indigo",
                                                onConfirm: async () => {
                                                  window.location.href = `/?biz=${t.id}`;
                                                },
                                              });
                                            }}
                                            className="px-2.5 py-1 rounded-lg bg-sky-50 dark:bg-sky-950/50 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 font-bold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                                          >
                                            Open Store
                                          </button>
                                          <button
                                            type="button"
                                            onClick={() => setEditingTenant(t)}
                                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-200 font-bold cursor-pointer"
                                          >
                                            Edit
                                          </button>
                                          {!t.is_claimed_by_me && (
                                            <button
                                              type="button"
                                              onClick={() => setClaimStoreTarget(t)}
                                              className="px-2.5 py-1 rounded-lg bg-teal-50 dark:bg-teal-950/50 text-teal-800 dark:text-teal-200 border border-teal-200 dark:border-teal-700/50 font-bold cursor-pointer"
                                            >
                                              Mark as My Store
                                            </button>
                                          )}
                                          {!isSyncedPartner && t.status === "active" && (
                                            <button
                                              type="button"
                                              onClick={() => {
                                                const disabling = t.ai_enabled;
                                                setAdminConfirmNotes("");
                                                setAdminConfirm({
                                                  title: disabling ? `Disable AI for "${t.name}"?` : `Enable AI for "${t.name}"?`,
                                                  message: disabling
                                                    ? `Turn off WhatsFlow AI responses for "${t.name}"?`
                                                    : `Turn on WhatsFlow AI responses for "${t.name}"?`,
                                                  confirmLabel: disabling ? "Yes, Disable AI" : "Yes, Enable AI",
                                                  tone: disabling ? "amber" : "emerald",
                                                  onConfirm: async () =>
                                                    handleQuickTenantPatch(t.id, {
                                                      ai_enabled: !t.ai_enabled,
                                                    }),
                                                });
                                              }}
                                              className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-200 font-bold cursor-pointer"
                                            >
                                              {t.ai_enabled ? "Disable AI" : "Enable AI"}
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            disabled={togglingTenantId === t.id}
                                            onClick={() => {
                                              const pausing = t.status === "active";
                                              setAdminConfirmNotes("");
                                              setAdminConfirm({
                                                title: pausing ? `Pause / Suspend "${t.name}"?` : `Resume "${t.name}"?`,
                                                message: pausing
                                                  ? `Suspending "${t.name}" will pause AI replies and workspace access until resumed.`
                                                  : `Restore active status for "${t.name}"?`,
                                                confirmLabel: pausing ? "Yes, Pause" : "Yes, Resume",
                                                tone: pausing ? "rose" : "emerald",
                                                onConfirm: async () =>
                                                  handleQuickTenantPatch(t.id, {
                                                    status: pausing ? "suspended" : "active",
                                                  }),
                                              });
                                            }}
                                            className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 font-bold cursor-pointer disabled:opacity-60"
                                          >
                                            <ButtonLoader
                                              busy={togglingTenantId === t.id}
                                              busyText={t.status === "active" ? "Pausing..." : "Resuming..."}
                                              idleText={t.status === "active" ? "Pause" : "Resume"}
                                            />
                                          </button>
                                        </div>
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </>
              )}
            </div>

            <div className="bg-slate-100/80 dark:bg-slate-900/60 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 text-xs text-gray-700 dark:text-slate-300 flex flex-wrap items-center justify-between gap-3">
              <div className="max-w-2xl">
                <strong>Businesses &amp; Connectors:</strong> View registered parent businesses and expand their child stores cleanly under <strong>Businesses</strong>.
              </div>
              <button
                type="button"
                onClick={() => setActiveTab("partners")}
                className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold cursor-pointer whitespace-nowrap"
              >
                Open Businesses Tab
              </button>
            </div>
          </div>
        )}

        {/* TAB 3: PLATFORM ADMINS & SYNCED USERS */}
        {activeTab === "owners" && (
          <div className="space-y-4">
            {/* Compact Toolbar: Search + Status Filter Dropdown + Add User Modal Trigger */}
            {(() => {
              const filterOptions = [
                { id: "all" as const, label: "All Users", count: userCounts.all, dot: "bg-slate-600", pillCls: "bg-slate-100 text-slate-800 border-slate-300 dark:bg-slate-800 dark:text-slate-100 dark:border-slate-700" },
                { id: "ready_to_approve" as const, label: "Ready to Approve", count: userCounts.ready_to_approve, dot: "bg-emerald-500", pillCls: "bg-emerald-50 text-emerald-800 border-emerald-300 dark:bg-emerald-950/60 dark:text-emerald-200 dark:border-emerald-500/40" },
                { id: "email_confirmed" as const, label: "Email Confirmed", count: userCounts.email_confirmed, dot: "bg-sky-500", pillCls: "bg-sky-50 text-sky-800 border-sky-300 dark:bg-sky-950/60 dark:text-sky-200 dark:border-sky-500/40" },
                { id: "unconfirmed_email" as const, label: "Unconfirmed Email", count: userCounts.unconfirmed_email, dot: "bg-amber-500", pillCls: "bg-amber-50 text-amber-800 border-amber-300 dark:bg-amber-950/60 dark:text-amber-200 dark:border-amber-500/40" },
                { id: "pending_review" as const, label: "Pending Approval", count: userCounts.pending_review, dot: "bg-yellow-500", pillCls: "bg-yellow-50 text-yellow-900 border-yellow-300 dark:bg-yellow-950/50 dark:text-yellow-200 dark:border-yellow-500/40" },
                { id: "approved" as const, label: "Approved", count: userCounts.approved, dot: "bg-teal-500", pillCls: "bg-teal-50 text-teal-800 border-teal-300 dark:bg-teal-950/60 dark:text-teal-200 dark:border-teal-500/40" },
                { id: "suspended" as const, label: "Suspended", count: userCounts.suspended, dot: "bg-rose-500", pillCls: "bg-rose-50 text-rose-800 border-rose-300 dark:bg-rose-950/60 dark:text-rose-200 dark:border-rose-500/40" },
              ];
              const activeOpt = filterOptions.find((o) => o.id === userFilter) || filterOptions[0];
              const nonAdminUsers = users.filter(
                (u) => !["super_admin", "developer"].includes((u.role || "").toLowerCase())
              );
              const enabledOwnersCount = nonAdminUsers.filter((u) => u.notifications_enabled).length;
              const allOwnersEnabled = nonAdminUsers.length > 0 && enabledOwnersCount === nonAdminUsers.length;
              const anyOwnersEnabled = enabledOwnersCount > 0;
              return (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 space-y-2.5">
                  <div className="flex flex-col sm:flex-row sm:items-center gap-2.5">
                    <input
                      value={userSearch}
                      onChange={(e) => {
                        setUserSearch(e.target.value);
                        setUserPage(1);
                      }}
                      placeholder="Search users by name, email, phone, store name, or role..."
                      className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2 text-xs text-gray-900 dark:text-white"
                    />
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <SectionSyncBadge busy={loadingUsers && users.length > 0} label="Updating users..." />

                      {/* Status Filter Dropdown */}
                      <div className="relative">
                        <button
                          type="button"
                          onClick={(e) => {
                            if (userFilterMenuPos) {
                              setUserFilterMenuPos(null);
                              return;
                            }
                            setUserFilterMenuPos(
                              computeViewportDropdownPosition(e.currentTarget.getBoundingClientRect(), {
                                preferredWidth: 240,
                                estimatedHeight: 310,
                                gap: 6,
                              })
                            );
                          }}
                          className={`inline-flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-extrabold border cursor-pointer transition whitespace-nowrap ${activeOpt.pillCls}`}
                        >
                          <span className={`w-2 h-2 rounded-full ${activeOpt.dot}`} />
                          <span>{activeOpt.label}</span>
                          <span className="px-1.5 py-0.2 rounded-full bg-black/10 dark:bg-white/15 text-[10px]">
                            {activeOpt.count}
                          </span>
                          <span className="text-[10px]">&#9662;</span>
                        </button>
                        {userFilterMenuPos && (() => {
                          const filterMenuNode = (
                            <div
                              className="fixed inset-0 z-[70]"
                              onClick={() => setUserFilterMenuPos(null)}
                            >
                              <div
                                onClick={(e) => e.stopPropagation()}
                                style={viewportDropdownStyle(userFilterMenuPos)}
                                className="rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 shadow-2xl p-1.5 space-y-1 overflow-y-auto overflow-x-hidden animate-modal-pop"
                              >
                                {filterOptions.map((opt) => {
                                  const selected = userFilter === opt.id;
                                  return (
                                    <button
                                      key={opt.id}
                                      type="button"
                                      onClick={() => {
                                        setUserFilter(opt.id);
                                        setUserPage(1);
                                        setUserFilterMenuPos(null);
                                      }}
                                      className={`w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl text-xs font-bold cursor-pointer transition ${
                                        selected
                                          ? `${opt.pillCls} border`
                                          : "hover:bg-gray-50 dark:hover:bg-slate-800 text-gray-800 dark:text-slate-200"
                                      }`}
                                    >
                                      <span className="inline-flex items-center gap-2">
                                        <span className={`w-2 h-2 rounded-full ${opt.dot}`} />
                                        <span>{opt.label}</span>
                                      </span>
                                      <span className="px-1.5 py-0.2 rounded-full bg-black/10 dark:bg-white/10 text-[10px] font-extrabold">
                                        {opt.count}
                                      </span>
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          );
                          return typeof document !== "undefined"
                            ? createPortal(filterMenuNode, document.body)
                            : filterMenuNode;
                        })()}
                      </div>

                      <button
                        type="button"
                        disabled={filteredUsers.length === 0}
                        onClick={() =>
                          setExportDataset({
                            title: "Platform Users & Signups",
                            filenameBase: "whatsflow_admin_users",
                            sheetName: "Users",
                            rows: filteredUsers,
                            columns: [
                              { header: "ID", accessor: (u: AdminUser) => `#${u.id}`, width: 6 },
                              { header: "Full Name", accessor: (u: AdminUser) => u.full_name || "", width: 18 },
                              { header: "Email", accessor: (u: AdminUser) => u.email, width: 24 },
                              { header: "Phone", accessor: (u: AdminUser) => u.phone || "", width: 15 },
                              { header: "Role", accessor: (u: AdminUser) => u.role, width: 12 },
                              { header: "Status", accessor: (u: AdminUser) => u.status, width: 12 },
                              { header: "Email Verified", accessor: (u: AdminUser) => Boolean(u.email_verified), width: 10 },
                              { header: "Email Alerts", accessor: (u: AdminUser) => Boolean(u.notifications_enabled), width: 10 },
                              { header: "Owned Stores", accessor: (u: AdminUser) => u.owned_store_count, width: 10 },
                              { header: "Created At", accessor: (u: AdminUser) => (u.created_at ? new Date(u.created_at).toLocaleString() : ""), width: 18 },
                            ],
                          })
                        }
                        className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40 whitespace-nowrap"
                      >
                        Export
                      </button>
                      <button
                        type="button"
                        onClick={() => setShowAddUserModal(true)}
                        className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer shadow-xs whitespace-nowrap"
                      >
                        + Add User
                      </button>
                    </div>
                  </div>

                  {/* Global Store Owner Email Notifications Master Toggle */}
                  <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2.5 border-t border-dashed border-gray-200 dark:border-slate-800 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-extrabold text-gray-800 dark:text-slate-100">
                        Store Owner Email Alerts:
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-bold border ${
                          allOwnersEnabled
                            ? "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-200 dark:border-emerald-500/40"
                            : anyOwnersEnabled
                            ? "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-200 dark:border-amber-500/40"
                            : "bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700"
                        }`}
                      >
                        {enabledOwnersCount} / {nonAdminUsers.length} ON
                      </span>
                      <span className="text-[11px] text-gray-500 dark:text-slate-400">
                        Super Admin &amp; Developer alerts stay unchanged. Owners can still override inside My Account.
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={togglingBulkNotifs || nonAdminUsers.length === 0}
                      onClick={() => {
                        const turnOn = !allOwnersEnabled;
                        setAdminConfirmNotes("");
                        setAdminConfirm({
                          title: turnOn
                            ? "Enable Email Alerts for All Store Owners?"
                            : "Disable Email Alerts for All Store Owners?",
                          message: turnOn
                            ? `Turn platform email notifications ON for all ${nonAdminUsers.length} store owner account(s)? Super Admin and Developer settings will stay untouched.`
                            : `Turn platform email notifications OFF for all ${nonAdminUsers.length} store owner account(s) while testing? Individual accounts can still turn alerts ON inside My Account -> Email Alerts.`,
                          confirmLabel: turnOn ? "Turn All ON" : "Turn All OFF",
                          tone: turnOn ? "emerald" : "amber",
                          onConfirm: async () => handleToggleBulkOwnerNotifications(turnOn),
                        });
                      }}
                      className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-xl text-[11px] font-extrabold border transition cursor-pointer disabled:opacity-60 whitespace-nowrap ${
                        allOwnersEnabled
                          ? "bg-amber-50 hover:bg-amber-100 text-amber-800 border-amber-300 dark:bg-amber-950/50 dark:text-amber-200 dark:border-amber-500/40"
                          : "bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-600"
                      }`}
                    >
                      {togglingBulkNotifs ? (
                        <ButtonLoader busy busyText="Updating..." idleText="" />
                      ) : allOwnersEnabled ? (
                        "Turn All Owner Alerts OFF"
                      ) : (
                        "Turn All Owner Alerts ON"
                      )}
                    </button>
                  </div>
                  {/* Super Admin / Developer Personal WhatsApp AI Tone */}
                  {authStatus?.user?.id !== undefined && (
                    <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2.5 border-t border-dashed border-gray-200 dark:border-slate-800 text-xs">
                      <div className="min-w-0">
                        <div className="font-extrabold text-gray-800 dark:text-slate-100">
                          My WhatsApp AI Tone (Super Admin / Developer):
                        </div>
                        <div className="text-[11px] text-gray-500 dark:text-slate-400">
                          Applies when chatting on WhatsApp with your phone number. Choose Developer mode for API/schema details, or a normal tone for simple everyday English.
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
                        <select
                          value={myAiTone}
                          onChange={(e) => setMyAiTone(e.target.value)}
                          aria-label="My Super Admin WhatsApp AI Tone"
                          className="w-full sm:w-auto min-w-0 max-w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-bold text-gray-900 dark:text-white"
                        >
                          <option value="developer_technical">Developer / Technical (APIs &amp; Schema)</option>
                          <option value="friendly_lagos">Warm &amp; Friendly (Simple English)</option>
                          <option value="formal">Formal / Corporate (Simple English)</option>
                          <option value="concise">Short &amp; Concise (Simple English)</option>
                          <option value="informal">Casual &amp; Relaxed (Simple English)</option>
                          <option value="luxury">Luxury Concierge (Simple English)</option>
                          <option value="playful">Funny &amp; Playful (Simple English)</option>
                        </select>
                        <button
                          type="button"
                          disabled={savingMyTone}
                          onClick={() => void handleSaveMyAiTone()}
                          className="w-full sm:w-auto whitespace-nowrap px-3.5 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                        >
                          <ButtonLoader busy={savingMyTone} busyText="Saving..." idleText="Save Tone" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}

            {/* Mobile (< 768px): 3-Tier Cards */}
            <div className="block md:hidden space-y-3">
              {loadingUsers && users.length === 0 ? (
                <CardGridSkeleton count={3} label="Loading user accounts..." />
              ) : paginatedUsers.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500">
                  No users match this filter.
                </div>
              ) : (
                paginatedUsers.map((u) => {
                  const verified = u.email_verified !== false;
                  const stores = getUserStores(u);
                  const statusBadge: MobileCardBadge =
                    u.status === "active"
                      ? { label: "Approved", variant: "emerald" }
                      : u.status === "pending_review"
                      ? { label: verified ? "Ready to Approve" : "Pending (Unconfirmed)", variant: "amber" }
                      : { label: "Suspended", variant: "red" };
                  return (
                    <ResponsiveMobileCard
                      key={u.id}
                      avatar={<span className="text-xs font-black">{(u.full_name || u.email).slice(0, 2).toUpperCase()}</span>}
                      title={u.full_name || u.email}
                      onTitleClick={() => openEditUserModal(u)}
                      subtitle={u.email}
                      badge={statusBadge}
                      rows={[
                        { label: "Email Status", value: verified ? "Email Confirmed" : "Email Unconfirmed", highlight: !verified },
                        { label: "Role & Phone", value: `${u.role.replace("_", " ").toUpperCase()} · ${u.phone || "No phone"}` },
                        { label: "Created", value: formatCreatedDate(u.created_at) },
                        {
                          label: "Owned Stores",
                          value:
                            stores.length > 0 ? (
                              <button
                                type="button"
                                onClick={() => setStoresModalUser(u)}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer"
                              >
                                <span className="truncate max-w-[165px]">
                                  {stores.length === 1 ? stores[0].name : `${stores.length} stores (${stores[0].name}...)`}
                                </span>
                                <span>&#9662;</span>
                              </button>
                            ) : (
                              <span className="text-gray-400 dark:text-slate-400">No stores yet</span>
                            ),
                        },
                      ]}
                      extraActions={[
                        {
                          label: "Edit Account",
                          variant: "secondary" as const,
                          onClick: () => openEditUserModal(u),
                        },
                        ...(u.status === "pending_review"
                          ? [
                              {
                                label: verified ? "Approve" : "Approve Anyway",
                                variant: (verified ? "primary" : "warning") as "primary" | "warning",
                                onClick: () => {
                                  setAdminConfirmNotes("");
                                  setAdminConfirm({
                                    title: verified ? `Approve ${u.email}?` : "Approve Account Without Confirmed Email?",
                                    message: verified
                                      ? `Approve ${u.email} so they can sign in and create businesses?`
                                      : `${u.email} has NOT confirmed their email yet. As Super Admin you can override and activate their account now; their Email Unconfirmed badge stays visible until verified.`,
                                    confirmLabel: verified ? "Approve Account" : "Approve Anyway",
                                    tone: verified ? "emerald" : "amber",
                                    onConfirm: async () => handleApproveUser(u),
                                  });
                                },
                              },
                            ]
                          : []),
                        ...(!verified
                          ? [
                              {
                                label: "Mark Verified",
                                variant: "secondary" as const,
                                onClick: () => {
                                  setAdminConfirmNotes("");
                                  setAdminConfirm({
                                    title: `Mark ${u.email} Verified?`,
                                    message: `Manually mark ${u.email} as Email Confirmed?`,
                                    confirmLabel: "Mark Verified",
                                    tone: "indigo",
                                    onConfirm: async () => handleMarkUserVerified(u),
                                  });
                                },
                              },
                            ]
                          : []),
                        {
                          label: "Reset Password",
                          variant: "secondary" as const,
                          onClick: () => {
                            setAdminConfirmNotes("");
                            setAdminConfirm({
                              title: "Send Password Reset & Temp Credentials?",
                              message: `A temporary password and confirmation link will be emailed directly to ${u.email}. The new password only takes effect when they confirm from their email.`,
                              confirmLabel: "Send Reset Email",
                              tone: "indigo",
                              onConfirm: async () => handleSendUserReset(u),
                            });
                          },
                        },
                        {
                          label: u.status === "active" ? "Suspend" : "Activate",
                          variant: "danger" as const,
                          onClick: () => {
                            const suspending = u.status === "active";
                            setAdminConfirmNotes("");
                            setAdminConfirm({
                              title: suspending ? `Suspend ${u.email}?` : `Activate ${u.email}?`,
                              message: suspending
                                ? `Suspending ${u.email} immediately blocks their sign-in access across WhatsFlow AI.`
                                : `Restore active login access for ${u.email}?`,
                              confirmLabel: suspending ? "Yes, Suspend User" : "Yes, Activate User",
                              tone: suspending ? "rose" : "emerald",
                              onConfirm: async () =>
                                handleUpdateUserPatch(u.id, {
                                  status: suspending ? "suspended" : "active",
                                }),
                            });
                          },
                        },
                      ]}
                    />
                  );
                })
              )}
              <div className="rounded-2xl overflow-hidden border border-gray-200 dark:border-slate-800">
                <Pagination
                  currentPage={userPage}
                  totalItems={filteredUsers.length}
                  pageSize={userPageSize}
                  onPageChange={setUserPage}
                  onPageSizeChange={(sz) => {
                    setUserPageSize(sz);
                    setUserPage(1);
                  }}
                  itemName="users"
                />
              </div>
            </div>

            {/* Desktop (>= 768px): Contained Table (Zero Horizontal Scroll) + Pagination */}
            <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
              {loadingUsers && users.length === 0 ? (
                <TableSectionSkeleton rows={4} cols={5} label="Loading user accounts..." />
              ) : (
              <>
              <div className="w-full">
              <table className="w-full table-fixed text-left text-xs">
                <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                  <tr>
                    <th className="p-3 w-[32%]">User &amp; Contact</th>
                    <th className="p-3 w-[16%]">Email Verification</th>
                    <th className="p-3 w-[22%]">Role / Stores</th>
                    <th className="p-3 w-[16%]">Account Status</th>
                    <th className="p-3 w-[14%] text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                  {paginatedUsers.map((u) => {
                    const verified = u.email_verified !== false;
                    const readyToApprove = verified && u.status === "pending_review";
                    const stores = getUserStores(u);
                    const isBusy = actionUserId === u.id;
                    return (
                    <tr key={u.id} className={readyToApprove ? "bg-emerald-50/40 dark:bg-emerald-950/15" : "hover:bg-gray-50/60 dark:hover:bg-slate-800/30"}>
                      <td className="p-3 align-middle">
                        <button
                          type="button"
                          onClick={() => openEditUserModal(u)}
                          title="Click to edit user account details"
                          className="font-bold text-gray-900 dark:text-white hover:text-indigo-600 dark:hover:text-indigo-300 truncate block max-w-full text-left cursor-pointer"
                        >
                          {u.full_name || "Unnamed User"}
                        </button>
                        <div className="text-[11px] text-gray-500 truncate" title={u.email}>{u.email}</div>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-0.5 text-[10px] text-gray-400">
                          {u.phone && <span className="font-mono truncate">{u.phone}</span>}
                          <span>Joined {formatCreatedDate(u.created_at)}</span>
                        </div>
                      </td>
                      <td className="p-3 align-middle">
                        <span
                          className={`inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold border whitespace-nowrap ${
                            verified
                              ? "bg-sky-50 text-sky-800 border-sky-200 dark:bg-sky-950/60 dark:text-sky-200 dark:border-sky-500/40"
                              : "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-200 dark:border-amber-500/40"
                          }`}
                        >
                          {verified ? "Confirmed" : "Unconfirmed"}
                        </span>
                      </td>
                      <td className="p-3 align-middle">
                        <div className="flex flex-col items-start gap-1 min-w-0">
                          <span className="uppercase font-bold text-[10px] tracking-wide px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 whitespace-nowrap">
                            {u.role.replace("_", " ")}
                          </span>
                          {stores.length > 0 ? (
                            <button
                              type="button"
                              onClick={() => setStoresModalUser(u)}
                              title={`Click to view all ${stores.length} store(s)`}
                              className="inline-flex items-center gap-1 max-w-full px-2 py-0.5 rounded-full bg-indigo-50 hover:bg-indigo-100 dark:bg-indigo-950/50 dark:hover:bg-indigo-900/60 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-[11px] font-bold cursor-pointer"
                            >
                              <span className="truncate">
                                {stores.length === 1 ? stores[0].name : `${stores.length} stores (${stores[0].name})`}
                              </span>
                              <span className="shrink-0">&#9662;</span>
                            </button>
                          ) : (
                            <span className="text-[11px] text-gray-400">No stores</span>
                          )}
                        </div>
                      </td>
                      <td className="p-3 align-middle">
                        <span
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border whitespace-nowrap ${
                            u.status === "active"
                              ? "bg-emerald-100 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-200 dark:border-emerald-500/40"
                              : u.status === "pending_review"
                              ? "bg-yellow-100 text-yellow-900 border-yellow-300 dark:bg-yellow-950/50 dark:text-yellow-200 dark:border-yellow-500/40"
                              : "bg-rose-100 text-rose-800 border-rose-200 dark:bg-rose-950/60 dark:text-rose-200 dark:border-rose-500/40"
                          }`}
                        >
                          {u.status === "pending_review" && (
                            <span className="w-1.5 h-1.5 rounded-full bg-amber-600 animate-pulse shrink-0" />
                          )}
                          {readyToApprove
                            ? "Ready to Approve"
                            : u.status === "pending_review"
                            ? "Pending Review"
                            : u.status === "active"
                            ? "Approved"
                            : "Suspended"}
                        </span>
                      </td>
                      <td className="p-3 align-middle text-right">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={(e) => openUserActionsMenu(u, e.currentTarget)}
                          className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-[11px] font-extrabold border transition cursor-pointer disabled:opacity-60 whitespace-nowrap ${
                            openUserMenu?.user.id === u.id
                              ? "bg-indigo-600 text-white border-indigo-600 shadow-xs"
                              : u.status === "pending_review"
                              ? verified
                                ? "bg-emerald-50 hover:bg-emerald-100 text-emerald-800 border-emerald-300 dark:bg-emerald-950/50 dark:text-emerald-200 dark:border-emerald-500/40"
                                : "bg-amber-50 hover:bg-amber-100 text-amber-800 border-amber-300 dark:bg-amber-950/50 dark:text-amber-200 dark:border-amber-500/40"
                              : "bg-white hover:bg-gray-50 dark:bg-slate-800 dark:hover:bg-slate-700 text-gray-800 dark:text-white border-gray-200 dark:border-slate-700"
                          }`}
                        >
                          {isBusy && <Spinner size="xs" />}
                          <span>{isBusy ? "Working..." : "Actions"}</span>
                          {!isBusy && <span className="text-[10px]">&#9662;</span>}
                        </button>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>
              <Pagination
                currentPage={userPage}
                totalItems={filteredUsers.length}
                pageSize={userPageSize}
                onPageChange={setUserPage}
                onPageSizeChange={(sz) => {
                  setUserPageSize(sz);
                  setUserPage(1);
                }}
                itemName="users"
              />
              </>
              )}
            </div>
          </div>
        )}

        {/* TAB: SETUP HELP REQUESTS */}
        {activeTab === "help" && (
          <div className="space-y-4">
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <input
                  value={helpSearch}
                  onChange={(e) => {
                    setHelpSearch(e.target.value);
                    setHelpPage(1);
                  }}
                  placeholder="Search help requests by store, requester email, topic, or message..."
                  className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3.5 py-2 text-xs text-gray-900 dark:text-white"
                />
                <div className="flex items-center gap-2 shrink-0">
                  <SectionSyncBadge busy={loadingHelp && helpRequests.length > 0} label="Updating requests..." />
                  <button
                    type="button"
                    disabled={filteredHelp.length === 0}
                    onClick={() =>
                      setExportDataset({
                        title: "Setup Help Requests",
                        filenameBase: "whatsflow_setup_help_requests",
                        sheetName: "Setup Help",
                        rows: filteredHelp,
                        columns: [
                          { header: "ID", accessor: (r: SetupHelpRequest) => `#${r.id}`, width: 6 },
                          { header: "Store Name", accessor: (r: SetupHelpRequest) => r.business_name, width: 18 },
                          { header: "Store Code", accessor: (r: SetupHelpRequest) => (r.store_code ? `#${r.store_code}` : ""), width: 14 },
                          { header: "Topic", accessor: (r: SetupHelpRequest) => r.topic, width: 14 },
                          { header: "Requester Name", accessor: (r: SetupHelpRequest) => r.requester_name || "", width: 16 },
                          { header: "Requester Email", accessor: (r: SetupHelpRequest) => r.requester_email, width: 22 },
                          { header: "Message", accessor: (r: SetupHelpRequest) => r.message, width: 32 },
                          { header: "Status", accessor: (r: SetupHelpRequest) => r.status, width: 12 },
                          { header: "Escalated", accessor: (r: SetupHelpRequest) => Boolean(r.escalated_to_super_admin), width: 10 },
                          { header: "Created At", accessor: (r: SetupHelpRequest) => (r.created_at ? new Date(r.created_at).toLocaleString() : ""), width: 18 },
                        ],
                      })
                    }
                    className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40 whitespace-nowrap"
                  >
                    Export
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {[
                  { id: "all" as const, label: "All Requests", count: helpCounts.all, activeCls: "bg-slate-900 text-white ring-2 ring-slate-400", idleCls: "bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-slate-700" },
                  { id: "open" as const, label: "Open", count: helpCounts.open, activeCls: "bg-amber-500 text-white ring-2 ring-amber-300", idleCls: "bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-200 border-amber-200 dark:border-amber-500/40" },
                  { id: "in_progress" as const, label: "In Progress", count: helpCounts.in_progress, activeCls: "bg-sky-600 text-white ring-2 ring-sky-300", idleCls: "bg-sky-50 dark:bg-sky-950/50 text-sky-800 dark:text-sky-200 border-sky-200 dark:border-sky-500/40" },
                  { id: "resolved" as const, label: "Resolved", count: helpCounts.resolved, activeCls: "bg-emerald-600 text-white ring-2 ring-emerald-300", idleCls: "bg-emerald-50 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-200 border-emerald-200 dark:border-emerald-500/40" },
                ].map((chip) => {
                  const isActive = helpFilter === chip.id;
                  return (
                    <button
                      key={chip.id}
                      type="button"
                      onClick={() => {
                        setHelpFilter(chip.id);
                        setHelpPage(1);
                      }}
                      className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-extrabold border transition-all cursor-pointer ${
                        isActive ? `${chip.activeCls} scale-[1.03] shadow-sm border-transparent` : `${chip.idleCls} hover:opacity-90`
                      }`}
                    >
                      <span>{chip.label}</span>
                      <span className={`px-1.5 py-0.2 rounded-full text-[10px] ${isActive ? "bg-white/25 text-white" : "bg-black/10 dark:bg-white/10"}`}>
                        {chip.count}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Mobile (< 768px): 3-Tier Cards */}
            <div className="block md:hidden space-y-3">
              {loadingHelp && helpRequests.length === 0 ? (
                <CardGridSkeleton count={3} label="Loading setup help requests..." />
              ) : paginatedHelp.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500">
                  No setup help requests found.
                </div>
              ) : (
                paginatedHelp.map((req) => (
                  <ResponsiveMobileCard
                    key={req.id}
                    avatar={<span className="text-xs font-black">#{req.id}</span>}
                    title={`${req.business_name} - ${req.topic}`}
                    subtitle={req.requester_email}
                    badge={{
                      label: req.status.replace("_", " "),
                      variant: req.status === "resolved" ? "emerald" : req.status === "in_progress" ? "blue" : "amber",
                    }}
                    rows={[
                      { label: "Requester", value: req.requester_name || req.requester_email },
                      { label: "Admin Access", value: req.allow_admin_access ? "Authorized" : "Guidance Only" },
                      { label: "Details", value: req.message },
                    ]}
                    extraActions={[
                      {
                        label: "Open Store",
                        variant: "primary",
                        disabled: !canOpenAnyStore,
                        onClick: () => {
                          if (!canOpenAnyStore) return;
                          window.location.href = `/?biz=${req.business_id}`;
                        },
                      },
                      ...(req.status !== "in_progress"
                        ? [
                            {
                              label: "In Progress",
                              variant: "secondary" as const,
                              onClick: () => void handleUpdateHelpRequest(req.id, "in_progress"),
                            },
                          ]
                        : []),
                      ...(req.status !== "resolved"
                        ? [
                            {
                              label: "Resolve",
                              variant: "primary" as const,
                              onClick: () => {
                                setAdminConfirmNotes(req.admin_notes || "");
                                setAdminConfirm({
                                  title: `Mark Setup Request #${req.id} Resolved`,
                                  message: `Send an email summary back to ${req.requester_email} letting them know their setup request for ${req.business_name} is complete.`,
                                  confirmLabel: "Mark Resolved",
                                  tone: "emerald",
                                  requireNotes: true,
                                  onConfirm: async (notes) => handleUpdateHelpRequest(req.id, "resolved", notes),
                                });
                              },
                            },
                          ]
                        : []),
                    ]}
                  />
                ))
              )}
              <div className="rounded-2xl overflow-hidden border border-gray-200 dark:border-slate-800">
                <Pagination
                  currentPage={helpPage}
                  totalItems={filteredHelp.length}
                  pageSize={helpPageSize}
                  onPageChange={setHelpPage}
                  onPageSizeChange={(sz) => {
                    setHelpPageSize(sz);
                    setHelpPage(1);
                  }}
                  itemName="requests"
                />
              </div>
            </div>

            {/* Desktop (>= 768px): Table + Pagination */}
            <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
              {loadingHelp && helpRequests.length === 0 ? (
                <TableSectionSkeleton rows={4} cols={5} label="Loading setup help requests..." />
              ) : (
              <>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                    <tr>
                      <th className="p-3">Business &amp; Topic</th>
                      <th className="p-3">Requester</th>
                      <th className="p-3">Message</th>
                      <th className="p-3">Status</th>
                      <th className="p-3">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                    {paginatedHelp.map((req) => (
                      <tr key={req.id}>
                        <td className="p-3">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-bold text-gray-900 dark:text-white">{req.business_name}</span>
                            {req.escalated_to_super_admin && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                                Escalated by Business Owner
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-indigo-600 dark:text-indigo-300 font-semibold">{req.topic}</div>
                        </td>
                        <td className="p-3">
                          <div className="font-semibold">{req.requester_name || "Owner"}</div>
                          <div className="text-[11px] text-gray-500">{req.requester_email}</div>
                        </td>
                        <td className="p-3 max-w-sm">
                          <p className="text-gray-700 dark:text-slate-200 line-clamp-2">{req.message}</p>
                          {req.admin_notes && (
                            <p className="text-[11px] text-emerald-700 dark:text-emerald-300 mt-1">
                              Note: {req.admin_notes}
                            </p>
                          )}
                        </td>
                        <td className="p-3">
                          <span
                            className={`px-2.5 py-1 rounded-full text-[11px] font-bold capitalize border ${
                              req.status === "resolved"
                                ? "bg-emerald-100 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-200"
                                : req.status === "in_progress"
                                ? "bg-sky-100 text-sky-800 border-sky-200 dark:bg-sky-950/60 dark:text-sky-200"
                                : "bg-amber-100 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-200"
                            }`}
                          >
                            {req.status.replace("_", " ")}
                          </span>
                        </td>
                        <td className="p-3">
                          <div className="flex flex-wrap gap-1.5">
                            <button
                              type="button"
                              disabled={!canOpenAnyStore}
                              title={
                                !canOpenAnyStore
                                  ? "Disabled in Super Admin Roles & Permissions (enable there when needed)"
                                  : `Open ${req.business_name} workspace`
                              }
                              onClick={() => {
                                if (!canOpenAnyStore) return;
                                setAdminConfirmNotes("");
                                setAdminConfirm({
                                  title: `Assist "${req.business_name}"?`,
                                  message: `Leave Super Admin Console and open ${req.business_name} workspace to assist with "${req.topic}"?`,
                                  confirmLabel: "Open Store",
                                  tone: "indigo",
                                  onConfirm: async () => {
                                    window.location.href = `/?biz=${req.business_id}`;
                                  },
                                });
                              }}
                              className="px-2.5 py-1 rounded-lg bg-sky-50 dark:bg-sky-950/50 text-sky-700 dark:text-sky-200 border border-sky-200 font-bold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                            >
                              Open Store to Assist
                            </button>
                            {req.status !== "in_progress" && req.status !== "resolved" && (
                              <button
                                type="button"
                                disabled={updatingHelpId === req.id}
                                onClick={() => void handleUpdateHelpRequest(req.id, "in_progress")}
                                className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 font-bold cursor-pointer disabled:opacity-60"
                              >
                                <ButtonLoader
                                  busy={updatingHelpId === req.id}
                                  busyText="Updating..."
                                  idleText="In Progress"
                                />
                              </button>
                            )}
                            {req.status !== "resolved" && (
                              <button
                                type="button"
                                disabled={updatingHelpId === req.id}
                                onClick={() => {
                                  setAdminConfirmNotes(req.admin_notes || "");
                                  setAdminConfirm({
                                    title: `Resolve Request #${req.id}`,
                                    message: `Mark ${req.business_name}'s help request resolved and email ${req.requester_email}.`,
                                    confirmLabel: "Mark Resolved",
                                    tone: "emerald",
                                    requireNotes: true,
                                    onConfirm: async (notes) => handleUpdateHelpRequest(req.id, "resolved", notes),
                                  });
                                }}
                                className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold cursor-pointer disabled:opacity-60"
                              >
                                <ButtonLoader
                                  busy={updatingHelpId === req.id}
                                  busyText="Resolving..."
                                  idleText="Resolve"
                                />
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination
                currentPage={helpPage}
                totalItems={filteredHelp.length}
                pageSize={helpPageSize}
                onPageChange={setHelpPage}
                onPageSizeChange={(sz) => {
                  setHelpPageSize(sz);
                  setHelpPage(1);
                }}
                itemName="requests"
              />
              </>
              )}
            </div>
          </div>
        )}

        {/* TAB 4: BUSINESSES */}
        {activeTab === "partners" && (
          <div className="space-y-4">
            {revealedPartnerCreds && (
              <div className="rounded-2xl border border-emerald-300 dark:border-emerald-500/50 bg-emerald-50 dark:bg-emerald-950/40 p-4 space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <strong className="text-emerald-900 dark:text-emerald-200">
                    Business Integration Credentials for {revealedPartnerCreds.name} ({revealedPartnerCreds.slug})
                  </strong>
                  <button
                    type="button"
                    onClick={() => setRevealedPartnerCreds(null)}
                    className="text-emerald-700 dark:text-emerald-300 font-bold cursor-pointer"
                  >
                    Dismiss
                  </button>
                </div>
                <p className="text-emerald-800 dark:text-emerald-200/90">
                  Share these credentials once with this business&apos;s server.
                </p>
                <div className="bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/30 rounded-xl p-3 font-mono text-[11px] space-y-1 overflow-x-auto">
                  <div>PARTNER_SLUG={revealedPartnerCreds.slug}</div>
                  <div>PARTNER_SECRET={revealedPartnerCreds.sync_secret}</div>
                  <div>SYNC_ENDPOINT=/api/v1/partners/{revealedPartnerCreds.slug}/sync</div>
                  <div>SSO_ENDPOINT=/api/v1/partners/{revealedPartnerCreds.slug}/sso</div>
                  <div>
                    SSO_LAUNCH_URL={typeof window !== "undefined" ? window.location.origin : ""}/?sso=&lt;token&gt;&amp;partner={revealedPartnerCreds.slug}
                  </div>
                  <div>WIDGET_CONFIG=/api/v1/partners/{revealedPartnerCreds.slug}/widget/config</div>
                  <div>WIDGET_CHAT=/api/v1/partners/{revealedPartnerCreds.slug}/widget/chat</div>
                </div>
              </div>
            )}

            <form
              onSubmit={handleCreatePartner}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-3"
            >
              <div>
                <h3 className="text-xs font-extrabold uppercase tracking-wide text-gray-800 dark:text-slate-100">
                  + Register New Business
                </h3>
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  Add a business platform so its owners can manage their stores, AI assistant, and website widget.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
                <input
                  required
                  value={partnerName}
                  onChange={(e) => setPartnerName(e.target.value)}
                  placeholder="Business Name *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <input
                  value={partnerSlugInput}
                  onChange={(e) => setPartnerSlugInput(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""))}
                  placeholder="Business Slug (e.g. acmepos)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <input
                  value={partnerApiBase}
                  onChange={(e) => setPartnerApiBase(e.target.value)}
                  placeholder="Website / App URL (Optional)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <input
                  value={partnerTenantsUrl}
                  onChange={(e) => setPartnerTenantsUrl(e.target.value)}
                  placeholder="Stores Sync URL (Optional)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <PhoneInput
                  value={partnerWaNumber}
                  onChange={(val) => setPartnerWaNumber(val)}
                  placeholder="WhatsApp Number (Optional)"
                  title="Registered WhatsApp AI number for this business"
                  inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-2 text-xs font-mono"
                  selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-1.5 py-2 text-[11px] font-semibold shrink-0"
                />
              </div>
              {saasPlans && saasPlanOrder.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">
                    WhatsFlow Subscription Plan:
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {saasPlanOrder.map((tKey) => {
                      const pl = saasPlans[tKey];
                      if (!pl) return null;
                      const active = newPartnerPlan === tKey;
                      return (
                        <button
                          key={tKey}
                          type="button"
                          onClick={() => setNewPartnerPlan(tKey)}
                          className={`px-3 py-1 rounded-xl text-[11px] font-extrabold border transition cursor-pointer ${
                            active
                              ? "bg-indigo-600 text-white border-indigo-600 shadow-xs"
                              : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-slate-200 border-gray-200 dark:border-slate-700 hover:bg-gray-100"
                          }`}
                        >
                          {pl.name} (₦{Number(pl.price_ngn || 0).toLocaleString()}/mo)
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                  type="submit"
                  disabled={creatingPartner}
                  className="bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl px-4 py-2 text-xs font-extrabold cursor-pointer disabled:opacity-60"
                >
                  <ButtonLoader
                    busy={creatingPartner}
                    busyText="Adding Business..."
                    idleText="+ Add Business"
                  />
                </button>
                <button
                  type="button"
                  disabled={partners.length === 0}
                  onClick={() =>
                    setExportDataset({
                      title: "Registered Businesses",
                      filenameBase: "whatsflow_businesses",
                      sheetName: "Businesses",
                      rows: partners,
                      columns: [
                        { header: "ID", accessor: (p: PartnerConnector) => `#${p.id}`, width: 6 },
                        { header: "Business Name", accessor: (p: PartnerConnector) => p.name, width: 20 },
                        { header: "Slug", accessor: (p: PartnerConnector) => p.slug, width: 12 },
                        { header: "Primary Owner", accessor: (p: PartnerConnector) => p.primary_owner_name || "", width: 18 },
                        { header: "Owner Email", accessor: (p: PartnerConnector) => p.primary_owner_email || "", width: 22 },
                        { header: "WhatsApp", accessor: (p: PartnerConnector) => p.whatsapp_number || "", width: 15 },
                        { header: "Stores Count", accessor: (p: PartnerConnector) => p.tenant_count, width: 10 },
                        { header: "Status", accessor: (p: PartnerConnector) => p.status, width: 12 },
                        { header: "Plan", accessor: (p: PartnerConnector) => p.subscription_plan_name || "WhatsFlow Scale", width: 16 },
                        { header: "Widget Enabled", accessor: (p: PartnerConnector) => Boolean(p.widget_enabled), width: 10 },
                        { header: "Created At", accessor: (p: PartnerConnector) => (p.created_at ? new Date(p.created_at).toLocaleString() : ""), width: 18 },
                      ],
                    })
                  }
                  className="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-40"
                >
                  Export Businesses
                </button>
              </div>
            </form>

            {/* Mobile (< 768px): 3-Tier Cards */}
            <div className="block md:hidden space-y-3">
              {loadingPartners && partners.length === 0 ? (
                <CardGridSkeleton count={2} label="Loading businesses..." />
              ) : paginatedPartners.length === 0 ? (
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500">
                  No businesses registered yet. Add a business above to get started.
                </div>
              ) : (
                paginatedPartners.map((p) => {
                  const ownersList = (p.owners || []).map((o) => o.full_name || o.email).filter(Boolean);
                  const badge: MobileCardBadge =
                    p.status === "pending_review"
                      ? { label: "Pending Approval", variant: "amber" }
                      : p.status === "active"
                      ? { label: "Active", variant: "emerald" }
                      : { label: "Paused", variant: "red" };
                  const initials = (p.name || "BZ")
                    .split(/\s+/)
                    .slice(0, 2)
                    .map((w) => w[0]?.toUpperCase() || "")
                    .join("");
                  return (
                    <ResponsiveMobileCard
                      key={p.id}
                      avatar={<span className="text-xs font-black">{initials || "BZ"}</span>}
                      title={p.name}
                      subtitle={`${p.slug} · ${p.tenant_count} store(s)`}
                      badge={badge}
                      rows={[
                        { label: "Plan", value: p.subscription_plan_name || "WhatsFlow Scale" },
                        { label: "Owner(s)", value: ownersList.join(", ") || p.primary_owner_name || "Unassigned" },
                        { label: "Email", value: p.primary_owner_email || "Not set" },
                        { label: "Phone", value: p.whatsapp_number || "Not set" },
                      ]}
                      extraActions={[
                        {
                          label: "View Business",
                          variant: "primary" as const,
                          onClick: () => setViewingBusinessSlug(p.slug),
                        },
                      ]}
                    />
                  );
                })
              )}
              <div className="rounded-2xl overflow-hidden border border-gray-200 dark:border-slate-800">
                <Pagination
                  currentPage={safePartnerPage}
                  totalItems={partners.length}
                  pageSize={partnerPageSize}
                  onPageChange={setPartnerPage}
                  onPageSizeChange={(sz) => {
                    setPartnerPageSize(sz);
                    setPartnerPage(1);
                  }}
                  itemName="businesses"
                />
              </div>
            </div>

            {/* Desktop (>= 768px): Clean Table + Pagination */}
            <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden">
              {loadingPartners && partners.length === 0 ? (
                <TableSectionSkeleton rows={4} cols={5} label="Loading businesses..." />
              ) : partners.length === 0 ? (
                <div className="p-8 text-center text-xs text-gray-500">
                  No businesses registered yet. Add a business above to get started.
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                        <tr>
                          <th className="p-3.5">Business</th>
                          <th className="p-3.5">Owner(s)</th>
                          <th className="p-3.5">Email &amp; Phone</th>
                          <th className="p-3.5">Status &amp; Vault</th>
                          <th className="p-3.5 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                        {paginatedPartners.map((p) => {
                          const owners = p.owners || [];
                          return (
                            <tr key={p.id} className="hover:bg-gray-50/70 dark:hover:bg-slate-800/40">
                              <td className="p-3.5">
                                <div className="font-extrabold text-sm text-gray-900 dark:text-white flex items-center gap-2">
                                  <span>{p.name}</span>
                                  <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 font-mono text-[10px] font-bold text-slate-700 dark:text-slate-300">
                                    {p.slug}
                                  </span>
                                </div>
                                <div className="text-[11px] text-gray-500 mt-0.5">
                                  {p.tenant_count} store(s) · Global AI: {platformBot?.assistant_name || p.unified_assistant_name || "Lina"}
                                </div>
                              </td>
                              <td className="p-3.5">
                                {owners.length === 0 ? (
                                  <span className="text-gray-400">No owner assigned</span>
                                ) : (
                                  <div className="space-y-1">
                                    {owners.map((o) => (
                                      <div key={o.user_id} className="flex items-center gap-1.5">
                                        <span className="font-semibold text-gray-900 dark:text-white">
                                          {o.full_name || o.email}
                                        </span>
                                        {o.is_primary && (
                                          <span className="px-1.5 py-0 rounded-full text-[9px] font-black uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200">
                                            Primary
                                          </span>
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </td>
                              <td className="p-3.5">
                                <div className="text-gray-900 dark:text-white font-medium">
                                  {p.primary_owner_email || "No primary email"}
                                </div>
                                <div className="text-[11px] text-gray-500 font-mono mt-0.5">
                                  {p.whatsapp_number || "No WhatsApp number"}
                                </div>
                              </td>
                              <td className="p-3.5">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span
                                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                                      p.status === "active"
                                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                                        : p.status === "pending_review"
                                        ? "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                                        : "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
                                    }`}
                                  >
                                    {p.status === "pending_review" ? "Pending" : p.status}
                                  </span>
                                  <span
                                    className={`px-2 py-0.5 rounded-full text-[10px] font-extrabold ${
                                      p.subscription_plan === "tier_1"
                                        ? "bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200"
                                        : p.subscription_plan === "tier_2"
                                        ? "bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-200"
                                        : "bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200"
                                    }`}
                                  >
                                    {p.subscription_plan_name || "WhatsFlow Scale"}
                                  </span>
                                  <span
                                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                                      p.has_vault_pin
                                        ? "bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/30 dark:text-emerald-300 dark:border-emerald-800"
                                        : "bg-slate-100 text-slate-600 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700"
                                    }`}
                                  >
                                    {p.has_vault_pin ? "Vault Set" : "Vault Not Set"}
                                  </span>
                                  {p.vault_reset_requested && (
                                    <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-100 text-amber-900 border border-amber-300">
                                      Reset Requested
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="p-3.5 text-right">
                                <button
                                  type="button"
                                  onClick={() => setViewingBusinessSlug(p.slug)}
                                  className="px-3.5 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer whitespace-nowrap"
                                >
                                  View Business
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <Pagination
                    currentPage={safePartnerPage}
                    totalItems={partners.length}
                    pageSize={partnerPageSize}
                    onPageChange={setPartnerPage}
                    onPageSizeChange={(sz) => {
                      setPartnerPageSize(sz);
                      setPartnerPage(1);
                    }}
                    itemName="businesses"
                  />
                </>
              )}
            </div>
          </div>
        )}

        {/* TAB 5: PLATFORM GENERAL AI */}
        {activeTab === "platform" && platformBot && (
          <div className="space-y-4">
            <div className="rounded-2xl border border-indigo-200 dark:border-indigo-800/60 bg-indigo-50/70 dark:bg-indigo-950/30 p-3.5 text-xs text-indigo-950 dark:text-indigo-200 leading-relaxed">
              <span className="font-extrabold">Global AI Name &amp; Platform Settings:</span> Settings here control <strong>WhatsFlow Platform AI</strong> (general SaaS questions, developer help, WhatsFlow&apos;s shared WhatsApp gateway) and set the single <strong>Global AI Assistant Name</strong> shared across WhatsFlow, all registered Businesses, all Stores, WhatsApp, and every Chatbox widget. Businesses still configure their own Chatbox Display Name, tone, greetings, and store catalogs independently.
            </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <form
              onSubmit={handleSavePlatformBot}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
            >
              <div>
                <h2 className="text-sm font-extrabold">WhatsFlow Platform General Assistant</h2>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Sets the single Global AI Name across the entire platform and answers WhatsFlow platform, onboarding, developer, and SaaS inquiries. Never leaks private store data.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">Platform Bot Name</label>
                  <input
                    value={botName}
                    onChange={(e) => setBotName(e.target.value)}
                    placeholder="WhatsFlow Platform AI"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold mb-1">Global AI Assistant Name (Platform-Wide)</label>
                  <input
                    value={botAssistant}
                    onChange={(e) => setBotAssistant(e.target.value)}
                    placeholder="Lina"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">Platform Owner / Super Admin Name</label>
                  <input
                    value={botOwnerName}
                    onChange={(e) => setBotOwnerName(e.target.value)}
                    placeholder="Platform Admin"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-[11px] font-semibold">
                      Escalation Phones ({botEscalations.length}/5 max)
                    </label>
                    {botEscalations.length < 5 && (
                      <button
                        type="button"
                        onClick={() =>
                          setBotEscalations((prev) => (prev.length >= 5 ? prev : [...prev, ""]))
                        }
                        className="text-[11px] font-bold text-indigo-600 dark:text-indigo-300 hover:underline cursor-pointer"
                      >
                        + Add Number
                      </button>
                    )}
                  </div>
                  <div className="space-y-1.5">
                    {botEscalations.map((num, idx) => (
                      <div key={idx} className="flex items-center gap-1.5">
                        <PhoneInput
                          wrapperClassName="flex-1"
                          value={num}
                          onChange={(val) => {
                            setBotEscalations((prev) => prev.map((v, i) => (i === idx ? val : v)));
                          }}
                          placeholder="8012345678"
                          inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                          selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-1.5 text-xs font-semibold shrink-0"
                        />
                        {botEscalations.length > 1 && (
                          <button
                            type="button"
                            onClick={() => setBotEscalations((prev) => prev.filter((_, i) => i !== idx))}
                            className="px-2 py-1.5 rounded-xl text-xs font-bold text-rose-500 border border-rose-300/40 cursor-pointer"
                          >
                            &times;
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              </div>
              <div>
                <label className="block text-[11px] font-semibold mb-1">Welcome Greeting</label>
                <input
                  value={botWelcome}
                  onChange={(e) => setBotWelcome(e.target.value)}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold mb-1">
                  Platform Overview, Plans &amp; Onboarding Context
                </label>
                <textarea
                  rows={5}
                  value={botSummary}
                  onChange={(e) => setBotSummary(e.target.value)}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">
                    Shared Meta WhatsApp Phone Number ID ({platformBot.has_whatsapp_phone ? "Connected" : "Optional"})
                  </label>
                  <input
                    value={botSharedPhoneId}
                    onChange={(e) => setBotSharedPhoneId(e.target.value)}
                    placeholder="Paste Meta Phone Number ID"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold mb-1">
                    Shared AI Display Number (For &quot;Continue on WhatsApp&quot;)
                  </label>
                  <PhoneInput
                    value={botDisplayNumber}
                    onChange={(val) => setBotDisplayNumber(val)}
                    placeholder="8012345678"
                    inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                    selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">
                    Software / Platform Developer Name
                  </label>
                  <input
                    value={botDeveloperName}
                    onChange={(e) => setBotDeveloperName(e.target.value)}
                    placeholder="Shown in Help Center & AI responses"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold mb-1">
                    Platform Support Email
                  </label>
                  <input
                    type="email"
                    value={botSupportEmail}
                    onChange={(e) => setBotSupportEmail(e.target.value)}
                    placeholder="support@example.com"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
              </div>
              <label className="inline-flex items-center gap-2 text-[11px] text-gray-600 dark:text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={botShareDevInAi}
                  onChange={(e) => setBotShareDevInAi(e.target.checked)}
                  className="rounded text-indigo-600"
                />
                <span>Allow AI assistant &amp; Help Center to share Developer Name publicly</span>
              </label>

              {/* WhatsFlow Chatbox Branding: Logo, Header Name, Button Label, Color */}
              <div className="rounded-xl border border-indigo-200/70 dark:border-indigo-500/30 bg-slate-50/80 dark:bg-slate-800/50 p-3 space-y-2.5">
                <div className="text-[11px] font-extrabold text-indigo-900 dark:text-indigo-200">
                  WhatsFlow Chatbox Logo, Name &amp; Button Label
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <div className="w-11 h-11 rounded-xl border border-gray-300 dark:border-slate-600 bg-white dark:bg-slate-900 flex items-center justify-center overflow-hidden shrink-0">
                    {botLogoUrl && !botLogoPreviewFailed ? (
                      <img
                        src={botLogoUrl}
                        alt="WhatsFlow Logo"
                        onError={() => setBotLogoPreviewFailed(true)}
                        className="w-full h-full object-contain p-1"
                      />
                    ) : (
                      <span className="text-xs font-black text-emerald-800 dark:text-emerald-300">WF</span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-[11px] font-bold cursor-pointer hover:border-indigo-500">
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp,image/gif"
                        className="hidden"
                        disabled={uploadingBotLogo}
                        onChange={(e) => {
                          const f = e.target.files?.[0] || null;
                          e.target.value = "";
                          void handleUploadPlatformLogo(f);
                        }}
                      />
                      {uploadingBotLogo ? "Uploading..." : (botLogoUrl ? "Change Logo" : "Upload Logo")}
                    </label>
                    {botLogoUrl && (
                      <button
                        type="button"
                        disabled={uploadingBotLogo}
                        onClick={() => {
                          setAdminConfirmNotes("");
                          setAdminConfirm({
                            title: "Remove WhatsFlow Chatbox Logo?",
                            message: "Remove the custom WhatsFlow chatbox logo? The widget will display brand initials instead.",
                            confirmLabel: "Yes, Remove Logo",
                            tone: "rose",
                            onConfirm: async () => handleRemovePlatformLogo(),
                          });
                        }}
                        className="px-2.5 py-1.5 rounded-lg border border-rose-200 dark:border-rose-700 text-[11px] font-bold text-rose-600 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/30 cursor-pointer disabled:opacity-50"
                      >
                        Remove Logo
                      </button>
                    )}
                  </div>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <div>
                    <label className="block text-[10px] font-bold mb-1">Chatbox Header Name</label>
                    <input
                      value={botChatboxName}
                      onChange={(e) => setBotChatboxName(e.target.value)}
                      placeholder="WhatsFlow Desk"
                      className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold mb-1">Floating Button Text</label>
                    <input
                      value={botButtonLabel}
                      onChange={(e) => setBotButtonLabel(e.target.value)}
                      placeholder="Chat with Lina"
                      className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold mb-1">Brand Accent Color</label>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="color"
                        value={/^#[0-9a-fA-F]{6}$/.test(botBrandColor) ? botBrandColor : "#064e3b"}
                        onChange={(e) => setBotBrandColor(e.target.value)}
                        className="w-8 h-8 rounded-lg border border-gray-300 dark:border-slate-700 cursor-pointer bg-transparent p-0"
                      />
                      <input
                        value={botBrandColor}
                        onChange={(e) => setBotBrandColor(e.target.value)}
                        placeholder="#064e3b"
                        className="flex-1 min-w-0 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs font-mono"
                      />
                    </div>
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={savingBot}
                  className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                >
                  <ButtonLoader busy={savingBot} busyText="Saving..." idleText="Save Platform AI" />
                </button>
                {!(platformBot.partner_slug || "").trim() && (
                  <button
                    type="button"
                    onClick={() => {
                      setBotName("WhatsFlow Platform AI");
                      setBotAssistant("Lina");
                      setBotWelcome(
                        "Hello! Welcome to WhatsFlow AI. Ask me how our WhatsApp & Web Chatbox AI works, how to set up your business or store, or how to get started."
                      );
                      setBotSummary(
                        "WhatsFlow AI is a 4-tier multi-tenant SaaS platform combining Meta WhatsApp Cloud API automation, an embeddable Website Chatbox Widget (<script src='.../embed/widget.js'>), and installable Mobile, iPhone & Desktop apps (/downloads: Instant Touch & Go PWA install, signed Android WhatsFlow.apk, and Windows Desktop WhatsFlow-Setup.exe) for businesses and multi-branch stores. Supports live REST/webhook catalog syncing, PDF/text Hybrid RAG knowledge bases, product photo search, playable voice notes with transcription, OTP store linking vaults & SSO, Paystack/Flutterwave/Bank Transfer checkout, self-teaching AI memory with rollback, and PDF/Excel/CSV exports."
                      );
                      setFaqFilename("whatsflow_complete_guide.txt");
                      setFaqText(
                        [
                          "WHAT IS WHATSFLOW AI: WhatsFlow AI is a multi-tenant AI customer support and sales automation platform built to serve businesses across Meta WhatsApp Cloud API, an embeddable Website Chatbox Widget, and installable Android, iPhone/iPad & Windows Desktop apps.",
                          "MOBILE, IPHONE & DESKTOP APPS (/downloads): Visit https://whatsflow-ai-auto.vercel.app/downloads (also linked from the login screen and user menu) for zero-app-store installation. Users get two easy options: 1) Touch & Go Instant Install directly from Android Chrome, Desktop Chrome/Edge, or iPhone/iPad Safari (Share -> Add to Home Screen), and 2) Standalone installers including a signed Android APK (WhatsFlow.apk powered by Capacitor with live auto-updates, voice notes, photo search, and file sharing) and the Windows Desktop installer (WhatsFlow-Setup.exe via Electron).",
                          "ONBOARDING & GETTING STARTED: 1) Create an account with Full Name, Email, required WhatsApp Phone Number (which links your stores & businesses on WhatsApp), and Password. 2) Confirm your email address and await Admin approval. 3) Register your Business under the Business Portal (and connect live API/webhook catalog feeds or embed your widget key) or manage individual Store workspaces and link stores safely via #Code + 6-digit OTP.",
                          "LIVE CAPABILITIES: Multimodal product image search (JPG, PNG, WebP, JFIF, HEIC), playable voice notes & speech transcription, real-time SSE dashboard Inbox, human agent takeover, Paystack/Flutterwave/Bank Transfer/Pay on Delivery order capture, missed-demand tracking, Cloudinary media cleanup, self-teaching Admin AI memory with Previous vs Latest rollback, and PDF/Excel/CSV exports.",
                          "SUPPORT & CUSTOM BUILDS: Need help configuring your business or building a custom integration? Use Contact Support on the login screen (WhatsApp or Support Form) or drop your WhatsApp/email here to reach our team."
                        ].join("\n\n")
                      );
                      setNotice("Loaded built-in WhatsFlow product guide into the fields below. Review and click Save Platform AI / Save & Index Knowledge.");
                    }}
                    className="px-3.5 py-2 rounded-xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/70 dark:bg-indigo-950/40 text-indigo-700 dark:text-indigo-200 text-xs font-extrabold hover:bg-indigo-100 dark:hover:bg-indigo-900/50 cursor-pointer"
                  >
                    Load Built-in WhatsFlow Guide
                  </button>
                )}
              </div>
            </form>

            <div className="space-y-4">
              <form
                onSubmit={handleUploadPlatformFaq}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
              >
                <h2 className="text-sm font-extrabold">Add Platform Knowledge / FAQ ({platformBot.name})</h2>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Add WhatsFlow SaaS overview, plans, onboarding steps, API capabilities, developer bio, or support policies. Use different Source Names for separate topics.
                </p>
                <input
                  value={faqFilename}
                  onChange={(e) => setFaqFilename(e.target.value)}
                  placeholder="Source Name (e.g. company_profile.txt, pricing.txt)"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <textarea
                  rows={6}
                  value={faqText}
                  onChange={(e) => setFaqText(e.target.value)}
                  placeholder="Example: Founded by... Starter Plan is... Support hours..."
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <button
                  type="submit"
                  disabled={savingFaq || faqText.trim().length < 10}
                  className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                >
                  <ButtonLoader busy={savingFaq} busyText="Indexing..." idleText="Save & Index Knowledge" />
                </button>
              </form>

              <form
                onSubmit={handleImportPlatformUrl}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-2.5"
              >
                <h3 className="text-xs font-extrabold uppercase tracking-wide">Import from Website URL</h3>
                <div className="flex gap-2">
                  <input
                    type="url"
                    required
                    value={botWebUrl}
                    onChange={(e) => setBotWebUrl(e.target.value)}
                    placeholder="https://yourplatform.com"
                    className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                  <button
                    type="submit"
                    disabled={importingBotUrl || !botWebUrl.trim()}
                    className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60 shrink-0"
                  >
                    <ButtonLoader busy={importingBotUrl} busyText="Importing..." idleText="Import URL" />
                  </button>
                </div>
                <label className="inline-flex items-center gap-2 text-[11px] text-gray-500 dark:text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={botWebFollow}
                    onChange={(e) => setBotWebFollow(e.target.checked)}
                    className="rounded text-indigo-600"
                  />
                  <span>Also scan Pricing / About / FAQ links on this domain</span>
                </label>
              </form>

              <form
                onSubmit={handleUploadPlatformPdf}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
              >
                <div>
                  <h3 className="text-xs font-extrabold uppercase tracking-wide">Upload PDF Brochure / Guide</h3>
                  <p className="text-[11px] text-gray-500 dark:text-slate-400 mt-0.5">
                    Attach product brochures, pricing sheets, or platform manuals for {platformBot.name}.
                  </p>
                </div>
                <FileUploadDropzone
                  kind="pdf"
                  accept=".pdf"
                  file={botPdfFile}
                  onFileSelect={setBotPdfFile}
                  disabled={uploadingBotPdf}
                  title="Click to choose PDF brochure or drag & drop here"
                  subtitle="Accepted: .pdf documents"
                />
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={uploadingBotPdf || !botPdfFile}
                    className="px-4 py-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 shrink-0"
                  >
                    <ButtonLoader busy={uploadingBotPdf} busyText="Uploading..." idleText="Upload & Index PDF" />
                  </button>
                </div>
              </form>
            </div>
          </div>

          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-extrabold uppercase tracking-wide">
                Indexed Knowledge Sources for {platformBot.name} ({botCatalogSources.length})
              </h3>
              <SectionSyncBadge busy={loadingBotCatalog} label="Loading sources..." />
            </div>
            {loadingBotCatalog && botCatalogSources.length === 0 ? (
              <CardGridSkeleton count={2} label="Loading knowledge sources..." />
            ) : botCatalogSources.length === 0 ? (
              <p className="text-xs text-gray-500 dark:text-slate-400">
                No knowledge sources indexed yet for {platformBot.name}. Add text, upload a PDF, or import a website URL above.
              </p>
            ) : (
              <div className="grid sm:grid-cols-2 gap-2.5">
                {botCatalogSources.map((src) => (
                  <div
                    key={src.filename}
                    className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/70 p-3 flex items-start justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-bold truncate">{src.filename}</div>
                      <div className="text-[11px] text-gray-500 dark:text-slate-400 line-clamp-2 mt-0.5">
                        {src.preview}...
                      </div>
                      <div className="text-[10px] text-emerald-700 dark:text-emerald-300 font-semibold mt-1">
                        {src.chunk_count} chunk(s)
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={deletingSourceName === src.filename}
                      onClick={() => {
                        setAdminConfirmNotes("");
                        setAdminConfirm({
                          title: `Remove "${src.filename}"?`,
                          message: `Delete indexed knowledge source "${src.filename}" from ${platformBot.name}?`,
                          confirmLabel: "Yes, Remove",
                          tone: "rose",
                          onConfirm: async () => handleDeletePlatformSource(src.filename),
                        });
                      }}
                      className="px-2 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[11px] font-bold cursor-pointer shrink-0 disabled:opacity-60"
                    >
                      <ButtonLoader
                        busy={deletingSourceName === src.filename}
                        busyText="Removing..."
                        idleText="Remove"
                      />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <AdminAiMemoryCard
            initialTeachEnabled={whatsappAiTeachEnabled}
            defaultWorkspaceId={platformBot.id}
          />

          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-extrabold uppercase tracking-wide">AI Telemetry, Usage &amp; Error Traces</h3>
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  Live Gemini latency, token usage, estimated API cost, tool calls, and errors across channels.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {([1, 7, 30] as const).map((dOpt) => (
                  <button
                    key={dOpt}
                    type="button"
                    onClick={() => {
                      setAiObsDays(dOpt);
                      void loadAiObservability(dOpt);
                    }}
                    className={`px-2.5 py-1 rounded-lg text-[11px] font-bold cursor-pointer border ${
                      aiObsDays === dOpt
                        ? "bg-indigo-600 text-white border-indigo-600"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-slate-200 border-gray-200 dark:border-slate-700"
                    }`}
                  >
                    {dOpt === 1 ? "24h" : `${dOpt}d`}
                  </button>
                ))}
                <button
                  type="button"
                  disabled={loadingAiObs}
                  onClick={() => void loadAiObservability(aiObsDays)}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-indigo-400 cursor-pointer disabled:opacity-60"
                >
                  {loadingAiObs ? "Loading..." : "Refresh"}
                </button>
                <button
                  type="button"
                  disabled={pruningAiObs}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: "Prune Old AI Traces?",
                      message: "Delete AI telemetry traces older than 30 days? Recent metrics remain intact.",
                      confirmLabel: "Yes, Prune",
                      tone: "rose",
                      onConfirm: async () => handlePruneAiTraces(30),
                    });
                  }}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold border border-rose-200 dark:border-rose-800 text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/30 cursor-pointer disabled:opacity-60"
                >
                  {pruningAiObs ? "Pruning..." : "Prune > 30d"}
                </button>
              </div>
            </div>

            {aiObs ? (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                  {[
                    { k: "AI Turns", v: aiObs.summary.total_requests.toLocaleString() },
                    { k: "Avg Latency", v: `${aiObs.summary.avg_latency_ms} ms` },
                    { k: "P95 Latency", v: `${aiObs.summary.p95_latency_ms} ms` },
                    { k: "Total Tokens", v: aiObs.summary.total_tokens.toLocaleString() },
                    { k: "Est. Cost", v: `$${aiObs.summary.estimated_cost_usd.toFixed(4)}` },
                    { k: "Errors", v: `${aiObs.summary.error_count} (${aiObs.summary.error_rate_pct}%)` },
                  ].map((m) => (
                    <div key={m.k} className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/60 p-2.5">
                      <div className="text-[10px] font-bold text-gray-500 dark:text-slate-400 uppercase">{m.k}</div>
                      <div className="text-sm font-black mt-0.5">{m.v}</div>
                    </div>
                  ))}
                </div>

                {aiObs.by_channel.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {aiObs.by_channel.map((ch) => (
                      <div key={ch.channel} className="px-3 py-1.5 rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/60 text-[11px]">
                        <span className="font-extrabold capitalize">{ch.channel.replace(/_/g, " ")}:</span>{" "}
                        {ch.requests} turns · {ch.avg_latency_ms}ms avg · {ch.total_tokens.toLocaleString()} tok
                        {ch.errors > 0 ? <span className="text-rose-600 dark:text-rose-400 font-bold"> · {ch.errors} err</span> : null}
                      </div>
                    ))}
                  </div>
                )}

                {aiObs.by_business.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-extrabold text-gray-600 dark:text-slate-300">Top Workspaces by Usage</div>
                    <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2">
                      {aiObs.by_business.slice(0, 6).map((b, i) => (
                        <div key={`${b.workspace_name}-${i}`} className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50/70 dark:bg-slate-800/40 px-3 py-2 text-[11px] flex items-center justify-between gap-2">
                          <span className="font-bold truncate">{b.workspace_name}</span>
                          <span className="text-gray-600 dark:text-slate-300 shrink-0">
                            {b.requests} req · {b.total_tokens.toLocaleString()} tok · ${b.estimated_cost_usd.toFixed(4)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {aiObs.recent_traces.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-extrabold text-gray-600 dark:text-slate-300">Recent AI Traces</div>
                    <div className="max-h-56 overflow-y-auto divide-y divide-gray-200 dark:divide-slate-800 rounded-xl border border-gray-200 dark:border-slate-700">
                      {aiObs.recent_traces.slice(0, 15).map((tr) => (
                        <div key={tr.id} className="px-3 py-2 text-[11px] flex flex-wrap items-center justify-between gap-2 bg-white dark:bg-slate-900">
                          <div className="min-w-0 flex-1">
                            <span className={`inline-block px-1.5 py-0.5 rounded font-bold mr-1.5 ${tr.status === "error" ? "bg-rose-100 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300" : "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300"}`}>
                              {tr.status.toUpperCase()}
                            </span>
                            <span className="font-bold">{tr.workspace_name}</span>
                            <span className="text-gray-500 dark:text-slate-400"> · {tr.channel} ({tr.mode}) · {tr.model_name}</span>
                            {tr.tool_calls && tr.tool_calls.length > 0 && (
                              <div className="text-[10px] text-indigo-600 dark:text-indigo-300 mt-0.5 truncate">
                                Tools: {tr.tool_calls.join(", ")}
                              </div>
                            )}
                            {tr.error_text && (
                              <div className="text-[10px] text-rose-600 dark:text-rose-400 mt-0.5 truncate">{tr.error_text}</div>
                            )}
                          </div>
                          <div className="text-right shrink-0 text-[10.5px] text-gray-500 dark:text-slate-400">
                            <div>{tr.latency_ms} ms · {tr.total_tokens} tok</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <p className="text-xs text-gray-500 dark:text-slate-400">
                {loadingAiObs ? "Loading AI telemetry..." : "No AI trace records logged yet for this window."}
              </p>
            )}
          </div>
          </div>
        )}

        {activeTab === "platform" && !platformBot && (
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-8 text-center space-y-3">
            <h2 className="text-sm font-extrabold">No Platform General Assistant Configured Yet</h2>
            <p className="text-xs text-gray-500 dark:text-slate-400 max-w-md mx-auto">
              Register a Partner Connector or initialize a Platform Assistant workspace to configure shared public AI branding and knowledge sources.
            </p>
            <button
              type="button"
              onClick={() => setActiveTab("partners")}
              className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer"
            >
              Go to Businesses
            </button>
          </div>
        )}

        {/* TAB 6: SUPER ADMIN ROLES & PERMISSIONS */}
        {activeTab === "roles" && (
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-extrabold text-gray-900 dark:text-white">
                  Super Admin Roles &amp; Permissions
                </h2>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Control sensitive Super Admin capabilities. Toggle any permission on or off and click Save Changes.
                </p>
              </div>
              {adminPermsDirty && (
                <span className="px-2.5 py-1 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[11px] font-extrabold">
                  Unsaved Changes
                </span>
              )}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {superAdminPermCatalog.map((item) => {
                const enabled = Boolean(superAdminPerms[item.key]);
                return (
                  <div
                    key={item.key}
                    className={`rounded-2xl border p-3.5 flex items-start justify-between gap-3 transition ${
                      enabled
                        ? "border-emerald-200 dark:border-emerald-800/60 bg-emerald-50/40 dark:bg-emerald-950/20"
                        : "border-amber-200 dark:border-amber-800/60 bg-amber-50/40 dark:bg-amber-950/20"
                    }`}
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                          {item.label}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase ${
                            enabled
                              ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200"
                              : "bg-amber-100 text-amber-900 dark:bg-amber-900/60 dark:text-amber-200"
                          }`}
                        >
                          {enabled ? "Enabled" : "Disabled"}
                        </span>
                      </div>
                      <p className="text-[11px] text-gray-600 dark:text-slate-300">
                        {item.description}
                      </p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={enabled}
                      onClick={() =>
                        setSuperAdminPerms((prev) => ({
                          ...prev,
                          [item.key]: !prev[item.key],
                        }))
                      }
                      className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${
                        enabled ? "bg-emerald-600" : "bg-gray-300 dark:bg-slate-700"
                      }`}
                    >
                      <span
                        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow transition ${
                          enabled ? "translate-x-5" : "translate-x-0"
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
                disabled={savingAdminPerms || !adminPermsDirty}
                onClick={() => {
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: "Save Super Admin Permissions?",
                    message: "Apply updated capability toggles across Super Admin accounts?",
                    confirmLabel: "Yes, Save Changes",
                    tone: "amber",
                    onConfirm: async () => handleSaveAdminPermissions(),
                  });
                }}
                className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
              >
                <ButtonLoader busy={savingAdminPerms} busyText="Saving Changes..." idleText="Save Changes" />
              </button>
            </div>

            {/* SaaS Subscription Plans & Categorized Feature Matrix */}
            <div className="pt-5 border-t border-gray-200 dark:border-slate-800 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                    WhatsFlow SaaS Plans &amp; Categorized Feature Permissions
                  </h3>
                  <p className="text-xs text-gray-500 dark:text-slate-400">
                    Customize the 3 SaaS subscription tiers, monthly prices (NGN &amp; USD), and toggle individual capabilities across every Store &amp; Business Portal tab.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {saasPlansDirty && (
                    <span className="px-2.5 py-1 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[11px] font-extrabold">
                      Unsaved Plan Changes
                    </span>
                  )}
                  <button
                    type="button"
                    disabled={resettingSaasPlans || loadingSaasPlans}
                    onClick={() => {
                      setAdminConfirmNotes("");
                      setAdminConfirm({
                        title: "Reset SaaS Plans to Default?",
                        message: "Restore all 3 WhatsFlow SaaS tiers, prices, and 26 feature switches back to factory defaults?",
                        confirmLabel: "Reset Plans",
                        tone: "amber",
                        onConfirm: async () => handleResetSaasPlans(),
                      });
                    }}
                    className="px-3 py-1.5 rounded-xl bg-gray-100 hover:bg-gray-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200 text-xs font-extrabold cursor-pointer disabled:opacity-50"
                  >
                    <ButtonLoader busy={resettingSaasPlans} busyText="Resetting..." idleText="Reset Defaults" />
                  </button>
                  <button
                    type="button"
                    disabled={savingSaasPlans || !saasPlans || !saasPlansDirty}
                    onClick={() => {
                      setAdminConfirmNotes("");
                      setAdminConfirm({
                        title: "Save All SaaS Plan Changes?",
                        message: "Publish updated subscription plan pricing and feature gates across all workspaces?",
                        confirmLabel: "Yes, Save All Plans",
                        tone: "emerald",
                        onConfirm: async () => handleSaveSaasPlans(),
                      });
                    }}
                    className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                  >
                    <ButtonLoader busy={savingSaasPlans} busyText="Saving Plans..." idleText="Save All Plans" />
                  </button>
                </div>
              </div>

              {loadingSaasPlans && !saasPlans ? (
                <CardGridSkeleton count={3} label="Loading SaaS plans & feature catalog..." />
              ) : !saasPlans || saasPlanOrder.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500 space-y-2">
                  <p>Unable to load SaaS plans right now.</p>
                  <button
                    type="button"
                    onClick={() => void refreshSection(["saas_plans"])}
                    className="px-3 py-1.5 rounded-xl bg-indigo-600 text-white text-xs font-bold cursor-pointer"
                  >
                    Retry Loading Plans
                  </button>
                </div>
              ) : (() => {
                const activeTierKey = saasPlans[selectedPlanTier] ? selectedPlanTier : saasPlanOrder[0];
                const activePlan = saasPlans[activeTierKey];
                const totalCatalogCount = saasFeatureCatalog.length;
                return (
                  <div className="space-y-4">
                    {/* Plan Tier Switcher Cards */}
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                      {saasPlanOrder.map((tKey) => {
                        const pl = saasPlans[tKey];
                        if (!pl) return null;
                        const selected = tKey === activeTierKey;
                        const enabledCount = saasFeatureCatalog.filter((f) => Boolean(pl.features?.[f.key])).length;
                        return (
                          <button
                            key={tKey}
                            type="button"
                            onClick={() => setSelectedPlanTier(tKey)}
                            className={`text-left rounded-2xl border p-3.5 transition cursor-pointer ${
                              selected
                                ? "border-indigo-600 bg-indigo-50/70 dark:bg-indigo-950/35 ring-2 ring-indigo-500/30"
                                : "border-gray-200 dark:border-slate-700 bg-gray-50/60 dark:bg-slate-800/40 hover:border-indigo-300"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-sm font-black text-gray-900 dark:text-white">{pl.name}</span>
                              {pl.badge && (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-black uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-900/60 dark:text-indigo-200">
                                  {pl.badge}
                                </span>
                              )}
                            </div>
                            <div className="mt-1 flex items-baseline gap-2">
                              <span className="text-base font-black text-emerald-700 dark:text-emerald-300">
                                ₦{Number(pl.price_ngn || 0).toLocaleString()}
                              </span>
                              <span className="text-xs font-bold text-gray-500 dark:text-slate-400">
                                / ${Number(pl.price_usd || 0).toLocaleString()} monthly
                              </span>
                            </div>
                            <p className="mt-1 text-[11px] text-gray-600 dark:text-slate-300 line-clamp-1">
                              {pl.tagline}
                            </p>
                            <div className="mt-2 inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 text-[10px] font-extrabold text-gray-700 dark:text-slate-200">
                              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                              {enabledCount} / {totalCatalogCount} features enabled
                            </div>
                          </button>
                        );
                      })}
                    </div>

                    {/* Editable Plan Details */}
                    {activePlan && (
                      <div className="rounded-2xl border border-indigo-200/80 dark:border-indigo-800/50 bg-indigo-50/30 dark:bg-slate-800/50 p-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-extrabold uppercase tracking-wide text-indigo-900 dark:text-indigo-200">
                            Editing Plan: {activePlan.name} ({activeTierKey})
                          </span>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => {
                                setAdminConfirmNotes("");
                                setAdminConfirm({
                                  title: `Enable All Features for ${activePlan.name}?`,
                                  message: `Turn ON all ${saasFeatureCatalog.length} platform features for ${activePlan.name} (${activeTierKey})? Click "Save All Plans" afterward to publish.`,
                                  confirmLabel: "Yes, Enable All",
                                  tone: "emerald",
                                  onConfirm: async () => {
                                    const allOn: Record<string, boolean> = {};
                                    for (const f of saasFeatureCatalog) allOn[f.key] = true;
                                    setSaasPlans((prev) =>
                                      prev ? { ...prev, [activeTierKey]: { ...prev[activeTierKey], features: allOn } } : prev
                                    );
                                  },
                                });
                              }}
                              className="px-2.5 py-1 rounded-lg bg-emerald-100 hover:bg-emerald-200 text-emerald-900 text-[11px] font-extrabold cursor-pointer"
                            >
                              Enable All Features
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setAdminConfirmNotes("");
                                setAdminConfirm({
                                  title: `Disable All Features for ${activePlan.name}?`,
                                  message: `Turn OFF every feature on ${activePlan.name} (${activeTierKey})? Subscribers on this tier will lose gated tools once saved.`,
                                  confirmLabel: "Yes, Disable All",
                                  tone: "rose",
                                  onConfirm: async () => {
                                    const allOff: Record<string, boolean> = {};
                                    for (const f of saasFeatureCatalog) allOff[f.key] = false;
                                    setSaasPlans((prev) =>
                                      prev ? { ...prev, [activeTierKey]: { ...prev[activeTierKey], features: allOff } } : prev
                                    );
                                  },
                                });
                              }}
                              className="px-2.5 py-1 rounded-lg bg-rose-100 hover:bg-rose-200 text-rose-900 text-[11px] font-extrabold cursor-pointer"
                            >
                              Disable All
                            </button>
                          </div>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
                          <label className="space-y-1">
                            <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">Plan Name</span>
                            <input
                              type="text"
                              value={activePlan.name}
                              onChange={(e) =>
                                setSaasPlans((prev) =>
                                  prev
                                    ? { ...prev, [activeTierKey]: { ...prev[activeTierKey], name: e.target.value } }
                                    : prev
                                )
                              }
                              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-bold"
                            />
                          </label>
                          <label className="space-y-1">
                            <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">Monthly Price (NGN)</span>
                            <input
                              type="number"
                              min={0}
                              value={activePlan.price_ngn}
                              onChange={(e) =>
                                setSaasPlans((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        [activeTierKey]: {
                                          ...prev[activeTierKey],
                                          price_ngn: Math.max(0, Number(e.target.value) || 0),
                                        },
                                      }
                                    : prev
                                )
                              }
                              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-mono font-bold"
                            />
                          </label>
                          <label className="space-y-1">
                            <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">Monthly Price (USD)</span>
                            <input
                              type="number"
                              min={0}
                              value={activePlan.price_usd}
                              onChange={(e) =>
                                setSaasPlans((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        [activeTierKey]: {
                                          ...prev[activeTierKey],
                                          price_usd: Math.max(0, Number(e.target.value) || 0),
                                        },
                                      }
                                    : prev
                                )
                              }
                              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-mono font-bold"
                            />
                          </label>
                          <label className="space-y-1">
                            <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">Badge Label</span>
                            <input
                              type="text"
                              value={activePlan.badge || ""}
                              onChange={(e) =>
                                setSaasPlans((prev) =>
                                  prev
                                    ? { ...prev, [activeTierKey]: { ...prev[activeTierKey], badge: e.target.value } }
                                    : prev
                                )
                              }
                              placeholder="e.g. Most Popular"
                              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-semibold"
                            />
                          </label>
                          <label className="space-y-1 sm:col-span-2 lg:col-span-1">
                            <span className="text-[11px] font-bold text-gray-600 dark:text-slate-300">Tagline</span>
                            <input
                              type="text"
                              value={activePlan.tagline || ""}
                              onChange={(e) =>
                                setSaasPlans((prev) =>
                                  prev
                                    ? { ...prev, [activeTierKey]: { ...prev[activeTierKey], tagline: e.target.value } }
                                    : prev
                                )
                              }
                              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                            />
                          </label>
                        </div>

                        {/* Categorized Feature Toggles (8 Categories) */}
                        <div className="space-y-3 pt-2">
                          {groupedSaasCategories.map((cat) => {
                            const catEnabled = cat.items.filter((f) => Boolean(activePlan.features?.[f.key])).length;
                            return (
                              <div
                                key={cat.key}
                                className="rounded-2xl border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-3.5 space-y-2.5"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-slate-800 pb-2">
                                  <div className="flex items-center gap-2">
                                    <span className="text-xs font-black text-gray-900 dark:text-white">
                                      {cat.label}
                                    </span>
                                    <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-[10px] font-extrabold text-slate-700 dark:text-slate-300">
                                      {catEnabled}/{cat.items.length} ON
                                    </span>
                                  </div>
                                  <div className="flex items-center gap-1.5">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setSaasPlans((prev) => {
                                          if (!prev) return prev;
                                          const nextFeats = { ...(prev[activeTierKey]?.features || {}) };
                                          for (const f of cat.items) nextFeats[f.key] = true;
                                          return {
                                            ...prev,
                                            [activeTierKey]: { ...prev[activeTierKey], features: nextFeats },
                                          };
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded-lg bg-emerald-50 hover:bg-emerald-100 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 text-[10px] font-extrabold cursor-pointer"
                                    >
                                      All ON
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setSaasPlans((prev) => {
                                          if (!prev) return prev;
                                          const nextFeats = { ...(prev[activeTierKey]?.features || {}) };
                                          for (const f of cat.items) nextFeats[f.key] = false;
                                          return {
                                            ...prev,
                                            [activeTierKey]: { ...prev[activeTierKey], features: nextFeats },
                                          };
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded-lg bg-amber-50 hover:bg-amber-100 dark:bg-amber-950/40 text-amber-800 dark:text-amber-300 text-[10px] font-extrabold cursor-pointer"
                                    >
                                      All OFF
                                    </button>
                                  </div>
                                </div>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                  {cat.items.map((feat) => {
                                    const isOn = Boolean(activePlan.features?.[feat.key]);
                                    return (
                                      <div
                                        key={feat.key}
                                        className={`rounded-xl border p-2.5 flex items-start justify-between gap-2.5 transition ${
                                          isOn
                                            ? "border-emerald-200 dark:border-emerald-800/50 bg-emerald-50/40 dark:bg-emerald-950/20"
                                            : "border-gray-200 dark:border-slate-800 bg-gray-50/60 dark:bg-slate-800/30"
                                        }`}
                                      >
                                        <div className="space-y-0.5">
                                          <div className="flex flex-wrap items-center gap-1.5">
                                            <span className="text-xs font-bold text-gray-900 dark:text-white">
                                              {feat.label}
                                            </span>
                                            <span
                                              className={`px-1.5 py-0.5 rounded-full text-[9px] font-black uppercase ${
                                                isOn
                                                  ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200"
                                                  : "bg-gray-200 text-gray-600 dark:bg-slate-700 dark:text-slate-300"
                                              }`}
                                            >
                                              {isOn ? "ON" : "OFF"}
                                            </span>
                                          </div>
                                          <p className="text-[11px] text-gray-600 dark:text-slate-300 leading-snug">
                                            {feat.description}
                                          </p>
                                        </div>
                                        <button
                                          type="button"
                                          role="switch"
                                          aria-checked={isOn}
                                          onClick={() =>
                                            setSaasPlans((prev) => {
                                              if (!prev) return prev;
                                              const curPlan = prev[activeTierKey];
                                              return {
                                                ...prev,
                                                [activeTierKey]: {
                                                  ...curPlan,
                                                  features: {
                                                    ...(curPlan?.features || {}),
                                                    [feat.key]: !isOn,
                                                  },
                                                },
                                              };
                                            })
                                          }
                                          className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${
                                            isOn ? "bg-emerald-600" : "bg-gray-300 dark:bg-slate-700"
                                          }`}
                                        >
                                          <span
                                            className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${
                                              isOn ? "translate-x-4" : "translate-x-0"
                                            }`}
                                          />
                                        </button>
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })()}
            </div>

            <div className="pt-4 border-t border-gray-200 dark:border-slate-800 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-extrabold uppercase tracking-wide text-gray-900 dark:text-white">
                    Store Verification OTP Expiration Timer
                  </h3>
                  <p className="text-[11px] text-gray-500 dark:text-slate-400">
                    Controls how long 6-digit Store OTP codes stay valid before expiring (default: 15 minutes).
                  </p>
                </div>
                {storeOtpTtl !== savedStoreOtpTtl && (
                  <span className="px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-extrabold">
                    Unsaved Timer
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {[
                  { label: "2 min", val: 2 },
                  { label: "5 min", val: 5 },
                  { label: "15 min (Default)", val: 15 },
                  { label: "1 hour", val: 60 },
                  { label: "24 hours", val: 1440 },
                ].map((preset) => (
                  <button
                    key={preset.val}
                    type="button"
                    onClick={() => setStoreOtpTtl(preset.val)}
                    className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer border transition ${
                      storeOtpTtl === preset.val
                        ? "bg-indigo-600 text-white border-indigo-600"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-slate-200 border-gray-200 dark:border-slate-700"
                    }`}
                  >
                    {preset.label}
                  </button>
                ))}
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min={1}
                    max={10080}
                    value={storeOtpTtl}
                    onChange={(e) => setStoreOtpTtl(Math.max(1, Number(e.target.value) || 1))}
                    className="w-24 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-bold"
                  />
                  <span className="text-xs text-gray-500">minutes</span>
                </div>
                <button
                  type="button"
                  disabled={savingOtpTtl || storeOtpTtl === savedStoreOtpTtl}
                  onClick={() => void handleSaveStoreOtpTtl()}
                  className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={savingOtpTtl} busyText="Saving..." idleText="Save Timer" />
                </button>
              </div>
            </div>

            <div className="pt-4 border-t border-gray-200 dark:border-slate-800 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-extrabold uppercase tracking-wide text-gray-900 dark:text-white">
                    WhatsFlow Support Email (Security &amp; Escalation Contact)
                  </h3>
                  <p className="text-[11px] text-gray-500 dark:text-slate-400">
                    Shown in all security, OTP, login, and password-reset emails so users contact WhatsFlow Support directly if something looks unauthorized.
                  </p>
                </div>
                {platformSupportEmail.trim() !== savedPlatformSupportEmail.trim() && (
                  <span className="px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-extrabold">
                    Unsaved Email
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="email"
                  value={platformSupportEmail}
                  onChange={(e) => setPlatformSupportEmail(e.target.value)}
                  placeholder="support@whatsflow.ai"
                  className="flex-1 min-w-[220px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-semibold"
                />
                <button
                  type="button"
                  disabled={savingSupportEmail || platformSupportEmail.trim() === savedPlatformSupportEmail.trim()}
                  onClick={() => void handleSavePlatformSupportEmail()}
                  className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={savingSupportEmail} busyText="Saving..." idleText="Save Support Email" />
                </button>
              </div>
            </div>

            <div className="pt-4 border-t border-gray-200 dark:border-slate-800 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-extrabold uppercase tracking-wide text-gray-900 dark:text-white">
                    Log &amp; Cloudinary Storage Auto-Cleanup
                  </h3>
                  <p className="text-[11px] text-gray-500 dark:text-slate-400">
                    Automatically purge deleted message logs and remove their Cloudinary audio/images after the selected number of days.
                  </p>
                </div>
                {retentionDays !== savedRetentionDays && (
                  <span className="px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-extrabold">
                    Unsaved Retention
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={retentionDays}
                  onChange={(e) => setRetentionDays(Number(e.target.value))}
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-semibold text-gray-900 dark:text-white"
                >
                  <option value={15}>15 days</option>
                  <option value={30}>30 days (Default)</option>
                  <option value={40}>40 days</option>
                  <option value={50}>50 days</option>
                  <option value={60}>60 days</option>
                  <option value={90}>90 days</option>
                  <option value={0}>Never auto-delete</option>
                </select>
                <button
                  type="button"
                  disabled={savingRetention || retentionDays === savedRetentionDays}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: retentionDays === 0 ? "Disable Auto-Cleanup?" : `Set Storage Retention to ${retentionDays} Days?`,
                      message:
                        retentionDays === 0
                          ? "Soft-deleted logs and Cloudinary media will stay stored indefinitely until manually purged."
                          : `Soft-deleted message logs and attached Cloudinary media older than ${retentionDays} days will be purged automatically.`,
                      confirmLabel: "Yes, Save Retention",
                      tone: "amber",
                      onConfirm: async () => handleSaveRetentionPolicy(),
                    });
                  }}
                  className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={savingRetention} busyText="Saving..." idleText="Save Retention" />
                </button>
                <button
                  type="button"
                  disabled={runningRetentionCleanup}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: "Run Storage Cleanup Now?",
                      message: `Permanently purge expired deleted logs${retentionDays > 0 ? ` older than ${retentionDays} days` : ""} and remove their Cloudinary media files? This cannot be undone.`,
                      confirmLabel: "Yes, Run Cleanup",
                      tone: "rose",
                      onConfirm: async () => handleRunRetentionNow(),
                    });
                  }}
                  className="px-4 py-1.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800 text-indigo-700 dark:text-indigo-300 text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={runningRetentionCleanup} busyText="Cleaning..." idleText="Run Cleanup Now" />
                </button>
              </div>
            </div>
          </div>
        )}

        {activeTab === "messages" && (
          <MessageLogPanel
            listUrl="/api/v1/admin/message-logs"
            deleteUrl="/api/v1/admin/message-logs/delete"
            title="WhatsFlow Platform Message Log"
            subtitle="Direct WhatsApp messages, Web Chatbox inquiries, and unresolved escalations across WhatsFlow Platform AI and connected workspaces."
            showWorkspaceFilter
          />
        )}
        <footer className="pt-4 pb-2 text-center text-[11px] text-gray-500 dark:text-slate-400">
          WhatsFlow AI &middot; Developed by{" "}
          <span className="font-bold text-gray-700 dark:text-slate-200">
            {authStatus?.platform_info?.developer_name || "Azeez Ololade Musa"}
          </span>
          {(savedPlatformSupportEmail || authStatus?.platform_info?.support_email) && (
            <>
              {" "}&middot; Support:{" "}
              <a
                href={`mailto:${savedPlatformSupportEmail || authStatus?.platform_info?.support_email}`}
                className="font-semibold text-indigo-700 dark:text-indigo-300 hover:underline"
              >
                {savedPlatformSupportEmail || authStatus?.platform_info?.support_email}
              </a>
            </>
          )}
        </footer>
      </main>

      {editingTenant && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/70 flex items-center justify-center p-4"
          onClick={() => togglingTenantId !== editingTenant.id && setEditingTenant(null)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleQuickTenantPatch(editingTenant.id, {
                name: editingTenant.name.trim(),
                owner_user_id: editingTenant.owner_user_id,
                store_code: editingTenant.store_code,
              });
            }}
            className="w-full max-w-md max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-sm font-extrabold">Edit Store #{editingTenant.id}</h3>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Store Name *</label>
              <input
                required
                minLength={2}
                value={editingTenant.name}
                onChange={(e) => setEditingTenant({ ...editingTenant, name: e.target.value })}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Assign Store Owner</label>
              <select
                value={editingTenant.owner_user_id ?? ""}
                onChange={(e) =>
                  setEditingTenant({
                    ...editingTenant,
                    owner_user_id: e.target.value ? Number(e.target.value) : null,
                  })
                }
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              >
                <option value="">Unclaimed</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.full_name || u.email} ({u.email})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Routing Store Code (#Code)</label>
              <input
                value={editingTenant.store_code}
                onChange={(e) =>
                  setEditingTenant({
                    ...editingTenant,
                    store_code: e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""),
                  })
                }
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={togglingTenantId === editingTenant.id}
                onClick={() => setEditingTenant(null)}
                className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={togglingTenantId === editingTenant.id}
                className="px-4 py-1.5 rounded-xl bg-indigo-600 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader
                  busy={togglingTenantId === editingTenant.id}
                  busyText="Saving..."
                  idleText="Save Changes"
                />
              </button>
            </div>
          </form>
        </div>
      )}

      <AccountSettingsModal
        open={showAccountModal}
        onClose={() => setShowAccountModal(false)}
        onUpdated={loadAdminData}
      />

      {openUserMenu && (() => {
        const u = openUserMenu.user;
        const verified = u.email_verified !== false;
        const stores = getUserStores(u);
        return (
          <div
            className="fixed inset-0 z-[70]"
            onClick={() => setOpenUserMenu(null)}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={viewportDropdownStyle(openUserMenu.pos)}
              className="rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 shadow-2xl p-1.5 space-y-1 overflow-y-auto overflow-x-hidden animate-modal-pop"
            >
              <div className="px-2.5 py-1.5 border-b border-gray-100 dark:border-slate-800">
                <div className="text-[11px] font-extrabold text-gray-900 dark:text-white truncate">
                  {u.full_name || u.email}
                </div>
                <div className="text-[10px] text-gray-500 truncate">{u.email}</div>
              </div>

              <button
                type="button"
                onClick={() => openEditUserModal(u)}
                className="w-full text-left px-2.5 py-2 rounded-xl text-xs font-bold text-indigo-700 dark:text-indigo-200 bg-indigo-50/70 hover:bg-indigo-100 dark:bg-indigo-950/50 dark:hover:bg-indigo-900/60 flex items-center justify-between cursor-pointer"
              >
                <span>Edit Account Details</span>
                <span className="text-[10px] opacity-75">Profile / Email</span>
              </button>

              {stores.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenUserMenu(null);
                    setStoresModalUser(u);
                  }}
                  className="w-full text-left px-2.5 py-2 rounded-xl text-xs font-bold text-sky-700 dark:text-sky-200 bg-sky-50/70 hover:bg-sky-100 dark:bg-sky-950/50 dark:hover:bg-sky-900/60 flex items-center justify-between cursor-pointer"
                >
                  <span>View Owned Stores</span>
                  <span className="px-1.5 py-0.2 rounded-full bg-sky-200/70 dark:bg-sky-800 text-[10px]">
                    {stores.length}
                  </span>
                </button>
              )}

              {u.status === "pending_review" && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenUserMenu(null);
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: verified ? `Approve ${u.email}?` : "Approve Account Without Confirmed Email?",
                      message: verified
                        ? `Approve ${u.email} so they can sign in and notify them via email?`
                        : `${u.email} has NOT confirmed their email yet. As Super Admin you can override and approve their account immediately; Email Unconfirmed remains visible until verified.`,
                      confirmLabel: verified ? "Approve Account" : "Approve Anyway",
                      tone: verified ? "emerald" : "amber",
                      onConfirm: async () => handleApproveUser(u),
                    });
                  }}
                  className={`w-full text-left px-2.5 py-2 rounded-xl text-xs font-extrabold cursor-pointer ${
                    verified
                      ? "bg-emerald-600 hover:bg-emerald-700 text-white"
                      : "bg-amber-500 hover:bg-amber-600 text-white"
                  }`}
                >
                  {verified ? "Approve Account" : "Approve Anyway (Override)"}
                </button>
              )}

              {!verified && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenUserMenu(null);
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: `Mark ${u.email} Verified?`,
                      message: `Manually mark ${u.email} as Email Confirmed?`,
                      confirmLabel: "Mark Verified",
                      tone: "indigo",
                      onConfirm: async () => handleMarkUserVerified(u),
                    });
                  }}
                  className="w-full text-left px-2.5 py-2 rounded-xl text-xs font-bold bg-sky-50 hover:bg-sky-100 dark:bg-sky-950/50 text-sky-700 dark:text-sky-200 border border-sky-200/70 dark:border-sky-500/30 cursor-pointer"
                >
                  Mark Email Verified
                </button>
              )}

              <button
                type="button"
                onClick={() => {
                  setOpenUserMenu(null);
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: "Send Password Reset & Temp Credentials?",
                    message: `Generate temporary login credentials and email a confirmation link strictly to ${u.email}. Their password stays unchanged until they click the confirmation link.`,
                    confirmLabel: "Send Reset Email",
                    tone: "indigo",
                    onConfirm: async () => handleSendUserReset(u),
                  });
                }}
                className="w-full text-left px-2.5 py-2 rounded-xl text-xs font-bold bg-indigo-50/50 hover:bg-indigo-100 dark:bg-indigo-950/40 text-indigo-700 dark:text-indigo-200 cursor-pointer"
              >
                Send Password Reset Email
              </button>

              <button
                type="button"
                onClick={() => {
                  setOpenUserMenu(null);
                  const suspending = u.status === "active";
                  setAdminConfirmNotes("");
                  setAdminConfirm({
                    title: suspending ? `Suspend ${u.email}?` : `Activate ${u.email}?`,
                    message: suspending
                      ? `Suspending ${u.email} immediately blocks their sign-in access across WhatsFlow AI.`
                      : `Restore active login access for ${u.email}?`,
                    confirmLabel: suspending ? "Yes, Suspend User" : "Yes, Activate User",
                    tone: suspending ? "rose" : "emerald",
                    onConfirm: async () =>
                      handleUpdateUserPatch(u.id, {
                        status: suspending ? "suspended" : "active",
                      }),
                  });
                }}
                className={`w-full text-left px-2.5 py-2 rounded-xl text-xs font-bold cursor-pointer ${
                  u.status === "active"
                    ? "bg-rose-50 hover:bg-rose-100 dark:bg-rose-950/50 text-rose-700 dark:text-rose-200"
                    : "bg-emerald-50 hover:bg-emerald-100 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-200"
                }`}
              >
                {u.status === "active" ? "Suspend Account" : "Activate Account"}
              </button>
            </div>
          </div>
        );
      })()}

      {storesModalUser && (() => {
        const stores = getUserStores(storesModalUser);
        return (
          <div
            className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
            onClick={() => setStoresModalUser(null)}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-md bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-3.5 shadow-2xl animate-modal-pop"
            >
              <div className="flex items-start justify-between gap-2 border-b border-gray-100 dark:border-slate-800 pb-3">
                <div className="min-w-0">
                  <h3 className="text-sm font-black text-gray-900 dark:text-white truncate">
                    Stores Owned by {storesModalUser.full_name || storesModalUser.email}
                  </h3>
                  <p className="text-[11px] text-gray-500 truncate">
                    {storesModalUser.email} · {stores.length} store(s)
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setStoresModalUser(null)}
                  className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
                >
                  Close
                </button>
              </div>
              {stores.length === 0 ? (
                <p className="text-xs text-gray-500 py-4 text-center">No stores registered under this user yet.</p>
              ) : (
                <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                  {stores.map((st) => (
                    <div
                      key={st.id}
                      className="rounded-xl border border-gray-200 dark:border-slate-700 bg-gray-50/70 dark:bg-slate-800/50 p-3 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="font-bold text-xs text-gray-900 dark:text-white truncate">
                          #{st.id} {st.name}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 mt-1 text-[10px]">
                          <span className="font-mono font-bold text-indigo-700 dark:text-indigo-300">
                            #{st.store_code}
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-slate-200/70 dark:bg-slate-700 uppercase font-bold">
                            {st.plan_tier}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded font-bold ${
                              st.status === "active" && st.ai_enabled
                                ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                                : st.status === "pending_approval"
                                ? "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                                : "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
                            }`}
                          >
                            {st.status === "active" ? (st.ai_enabled ? "AI Active" : "Paused") : st.status}
                          </span>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          const matched = tenants.find((t) => t.id === st.id);
                          setStoresModalUser(null);
                          if (matched) {
                            setActiveTab("tenants");
                            setEditingTenant(matched);
                          }
                        }}
                        className="px-2.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-[11px] font-bold cursor-pointer shrink-0"
                      >
                        Manage
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        );
      })()}

      {editingUser && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => actionUserId !== editingUser.id && setEditingUser(null)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const cleanPw = editingUser.new_password.trim();
              if (cleanPw.length > 0 && cleanPw.length < 8) {
                setErrorMsg("New password must be at least 8 characters long.");
                return;
              }
              void handleUpdateUserPatch(editingUser.id, {
                full_name: editingUser.full_name.trim(),
                email: editingUser.email.trim(),
                phone: editingUser.phone.trim(),
                role: editingUser.role,
                status: editingUser.status,
                email_verified: editingUser.email_verified,
                allowed_store_limit: Number(editingUser.allowed_store_limit) || 1,
                ...(cleanPw.length >= 8 ? { password: cleanPw } : {}),
              });
            }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700 p-5 sm:p-6 space-y-3.5 shadow-2xl animate-modal-pop"
          >
            <div className="flex items-start justify-between gap-2 border-b border-gray-100 dark:border-slate-800 pb-3">
              <div>
                <h3 className="text-sm font-black text-gray-900 dark:text-white">
                  Manage Account #{editingUser.id}
                </h3>
                <p className="text-[11px] text-gray-500">
                  Joined {formatCreatedDate(editingUser.created_at)} · Help user update account info or reset credentials
                </p>
              </div>
              <button
                type="button"
                onClick={() => setEditingUser(null)}
                className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Close
              </button>
            </div>

            <div className="grid sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-bold mb-1">Full Name</label>
                <input
                  required
                  value={editingUser.full_name}
                  onChange={(e) => setEditingUser({ ...editingUser, full_name: e.target.value })}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Email Address</label>
                <input
                  type="email"
                  required
                  value={editingUser.email}
                  onChange={(e) => setEditingUser({ ...editingUser, email: e.target.value })}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-bold mb-1">Phone Number</label>
              <PhoneInput
                value={editingUser.phone}
                onChange={(val) => setEditingUser({ ...editingUser, phone: val })}
                placeholder="800 000 0000"
                inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
              />
            </div>

            <div className="grid sm:grid-cols-3 gap-2.5">
              <div>
                <label className="block text-[11px] font-bold mb-1">Role</label>
                <select
                  value={editingUser.role}
                  onChange={(e) => setEditingUser({ ...editingUser, role: e.target.value })}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="store_owner">Store Owner</option>
                  <option value="developer">Developer</option>
                  <option value="super_admin">Super Admin</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Account Status</label>
                <select
                  value={editingUser.status}
                  onChange={(e) => setEditingUser({ ...editingUser, status: e.target.value })}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="active">Approved (Active)</option>
                  <option value="pending_review">Pending Review</option>
                  <option value="suspended">Suspended</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Max Store Limit</label>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={editingUser.allowed_store_limit}
                  onChange={(e) =>
                    setEditingUser({ ...editingUser, allowed_store_limit: Number(e.target.value) || 1 })
                  }
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs font-semibold text-gray-700 dark:text-slate-200 cursor-pointer pt-1">
              <input
                type="checkbox"
                checked={editingUser.email_verified}
                onChange={(e) => setEditingUser({ ...editingUser, email_verified: e.target.checked })}
                className="rounded text-indigo-600"
              />
              <span>Mark Email Address as Confirmed</span>
            </label>

            <div className="rounded-2xl border border-indigo-200 dark:border-indigo-500/30 bg-indigo-50/50 dark:bg-indigo-950/25 p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-extrabold text-indigo-900 dark:text-indigo-200">
                  Password Help / Reset
                </span>
                <button
                  type="button"
                  disabled={actionUserId === editingUser.id}
                  onClick={() => {
                    const targetUser = users.find((x) => x.id === editingUser.id);
                    if (!targetUser) return;
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: "Send Password Reset & Temp Credentials?",
                      message: `Email temporary login credentials + confirmation link to ${targetUser.email}.`,
                      confirmLabel: "Send Reset Email",
                      tone: "indigo",
                      onConfirm: async () => handleSendUserReset(targetUser),
                    });
                  }}
                  className="px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-[11px] font-bold cursor-pointer disabled:opacity-60"
                >
                  Send Reset Link to Email
                </button>
              </div>
              <PasswordInput
                preventAutofill
                name="admin_edit_user_new_pw"
                minLength={8}
                value={editingUser.new_password}
                onChange={(e) => setEditingUser({ ...editingUser, new_password: e.target.value })}
                placeholder="Or set a new password directly (min 8 chars, optional)"
                className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={actionUserId === editingUser.id}
                onClick={() => setEditingUser(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={actionUserId === editingUser.id}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader
                  busy={actionUserId === editingUser.id}
                  busyText="Saving Account..."
                  idleText="Save Account Updates"
                />
              </button>
            </div>
          </form>
        </div>
      )}

      {showAddUserModal && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => !creatingUser && setShowAddUserModal(false)}
        >
          <form
            onSubmit={handleCreateUser}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700 p-5 sm:p-6 space-y-3.5 shadow-2xl animate-modal-pop"
          >
            <div className="flex items-start justify-between gap-2 border-b border-gray-100 dark:border-slate-800 pb-3">
              <div>
                <h3 className="text-sm font-black text-gray-900 dark:text-white">
                  Add New User Account
                </h3>
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  Add team logins (Developer / Super Admin) or Direct Business Owners. Accounts added by Super Admin are active immediately.
                </p>
              </div>
              <button
                type="button"
                disabled={creatingUser}
                onClick={() => setShowAddUserModal(false)}
                className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Close
              </button>
            </div>

            <div className="grid sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-bold mb-1">Full Name *</label>
                <input
                  required
                  value={newOwnerName}
                  onChange={(e) => setNewOwnerName(e.target.value)}
                  placeholder="Full Name *"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Email Address *</label>
                <input
                  type="email"
                  required
                  value={newOwnerEmail}
                  onChange={(e) => setNewOwnerEmail(e.target.value)}
                  placeholder="Email Address *"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-bold mb-1">WhatsApp Phone Number *</label>
              <PhoneInput
                value={newOwnerPhone}
                onChange={(val) => setNewOwnerPhone(val)}
                placeholder="800 000 0000"
                inputClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                selectClassName="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2 py-2 text-xs font-semibold shrink-0"
              />
              <p className="mt-1 text-[10px] text-gray-500 dark:text-slate-400">
                Required for WhatsApp AI recognition across all stores and businesses linked to this user.
              </p>
            </div>

            <div className="grid sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-bold mb-1">Password (min 8) *</label>
                <PasswordInput
                  preventAutofill
                  name="admin_add_user_pw"
                  required
                  minLength={8}
                  value={newOwnerPassword}
                  onChange={(e) => setNewOwnerPassword(e.target.value)}
                  placeholder="Password (min 8) *"
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-bold mb-1">Role *</label>
                <select
                  value={newOwnerRole}
                  onChange={(e) => setNewOwnerRole(e.target.value as "super_admin" | "developer" | "store_owner")}
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="store_owner">Direct Business Owner</option>
                  <option value="developer">Developer</option>
                  <option value="super_admin">Super Admin</option>
                </select>
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={creatingUser}
                onClick={() => setShowAddUserModal(false)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={creatingUser}
                className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
              >
                <ButtonLoader busy={creatingUser} busyText="Adding User..." idleText="+ Add User" />
              </button>
            </div>
          </form>
        </div>
      )}

      {adminConfirm && (
        <div
          className="fixed inset-0 z-[80] bg-slate-950/70 flex items-center justify-center p-4"
          onClick={() => !adminConfirmBusy && setAdminConfirm(null)}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            className="w-full max-w-md max-h-[90vh] overflow-y-auto bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-3.5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-sm font-black text-gray-900 dark:text-white">{adminConfirm.title}</h3>
            <p className="text-xs text-gray-600 dark:text-slate-300 leading-relaxed">{adminConfirm.message}</p>
            {adminConfirm.requireNotes && (
              <div>
                <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200 mb-1">
                  Admin Notes for Owner (Optional)
                </label>
                <textarea
                  rows={3}
                  value={adminConfirmNotes}
                  onChange={(e) => setAdminConfirmNotes(e.target.value)}
                  placeholder="Summary of configuration changes made..."
                  className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
              </div>
            )}
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={adminConfirmBusy}
                onClick={() => setAdminConfirm(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={adminConfirmBusy}
                onClick={async () => {
                  setAdminConfirmBusy(true);
                  try {
                    await adminConfirm.onConfirm(adminConfirmNotes);
                    setAdminConfirm(null);
                  } catch (err) {
                    setErrorMsg(err instanceof Error ? err.message : "Action failed.");
                    setAdminConfirm(null);
                  } finally {
                    setAdminConfirmBusy(false);
                  }
                }}
                className={`px-4 py-2 rounded-xl text-white text-xs font-extrabold cursor-pointer disabled:opacity-50 ${
                  adminConfirm.tone === "amber"
                    ? "bg-amber-600 hover:bg-amber-700"
                    : adminConfirm.tone === "emerald"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : adminConfirm.tone === "rose"
                    ? "bg-rose-600 hover:bg-rose-700"
                    : "bg-indigo-600 hover:bg-indigo-700"
                }`}
              >
                {adminConfirmBusy ? "Processing..." : adminConfirm.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      )}
      {/* PRIMARY OWNER EMAIL / TRANSFER MODAL */}
      {primaryOwnerModal && (
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => !savingPartnerModal && setPrimaryOwnerModal(null)}
        >
          <form
            onSubmit={handleSavePrimaryOwnerModal}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold">Update Primary Owner ({primaryOwnerModal.name})</h3>
              <button
                type="button"
                onClick={() => setPrimaryOwnerModal(null)}
                className="text-xs font-bold text-gray-400 cursor-pointer"
              >
                Close
              </button>
            </div>
            <p className="text-[11px] text-gray-500">
              Update the Primary Owner&apos;s email if they lost access, or transfer primary ownership to another registered account before sending a new Vault Passcode.
            </p>
            <div>
              <label className="block text-[11px] font-bold mb-1">Primary Owner Email *</label>
              <input
                type="email"
                required
                value={primaryOwnerModal.newEmail}
                onChange={(e) => setPrimaryOwnerModal((p) => (p ? { ...p, newEmail: e.target.value } : p))}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Full Name (Optional)</label>
              <input
                value={primaryOwnerModal.fullName}
                onChange={(e) => setPrimaryOwnerModal((p) => (p ? { ...p, fullName: e.target.value } : p))}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <label className="flex items-center gap-2 text-[11px] font-semibold cursor-pointer">
              <input
                type="checkbox"
                checked={primaryOwnerModal.updateExistingEmail}
                onChange={(e) =>
                  setPrimaryOwnerModal((p) => (p ? { ...p, updateExistingEmail: e.target.checked } : p))
                }
              />
              <span>Update existing Primary Owner&apos;s email directly (uncheck to transfer to another user)</span>
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setPrimaryOwnerModal(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingPartnerModal}
                className="px-4 py-2 rounded-xl bg-sky-600 text-white text-xs font-extrabold cursor-pointer"
              >
                <ButtonLoader busy={savingPartnerModal} busyText="Updating..." idleText="Save Primary Owner" />
              </button>
            </div>
          </form>
        </div>
      )}

      {/* NOTIFY BUSINESS OWNER MODAL */}
      {notifyOwnerModal && (
        <div
          className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => !savingPartnerModal && setNotifyOwnerModal(null)}
        >
          <form
            onSubmit={handleSendPartnerNotice}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold">Notify Business Owner ({notifyOwnerModal.name})</h3>
              <button
                type="button"
                onClick={() => setNotifyOwnerModal(null)}
                className="text-xs font-bold text-gray-400 cursor-pointer"
              >
                Close
              </button>
            </div>
            <p className="text-[11px] text-gray-500">
              Recipient: <strong>{notifyOwnerModal.ownerEmail || "No primary email"}</strong>
            </p>
            <div>
              <label className="block text-[11px] font-bold mb-1">Subject *</label>
              <input
                required
                value={notifyOwnerModal.subject}
                onChange={(e) => setNotifyOwnerModal((p) => (p ? { ...p, subject: e.target.value } : p))}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold mb-1">Advisory Message *</label>
              <textarea
                rows={4}
                required
                minLength={5}
                value={notifyOwnerModal.message}
                onChange={(e) => setNotifyOwnerModal((p) => (p ? { ...p, message: e.target.value } : p))}
                placeholder="Explain what needs attention on their Business setup or API..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setNotifyOwnerModal(null)}
                className="px-3.5 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingPartnerModal}
                className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-extrabold cursor-pointer"
              >
                <ButtonLoader busy={savingPartnerModal} busyText="Sending..." idleText="Send Notice" />
              </button>
            </div>
          </form>
        </div>
      )}

      {viewingBusiness && (() => {
        const p = viewingBusiness;
        const childStores = tenants.filter(
          (t) => (t.partner_slug || "").toLowerCase() === p.slug.toLowerCase()
        );
        return (
          <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
            <div
              role="dialog"
              aria-modal="true"
              className="w-full max-w-3xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 shadow-2xl p-5 space-y-4"
            >
              <div className="flex items-start justify-between gap-3 border-b border-gray-100 dark:border-slate-800 pb-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-extrabold text-gray-900 dark:text-white">{p.name}</h3>
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 font-mono text-[10px] font-bold">
                      {p.slug}
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                        p.status === "active"
                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                          : p.status === "pending_review"
                          ? "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200"
                          : "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
                      }`}
                    >
                      {p.status === "pending_review" ? "Pending Approval" : p.status}
                    </span>
                  </div>
                  <p className="text-[11px] text-gray-500 font-mono mt-1">
                    Secret: {p.secret_preview} · {childStores.length} store(s) · Global AI: {platformBot?.assistant_name || p.unified_assistant_name || "Lina"} · Widget: {p.widget_enabled === false ? "Paused" : "Active"}
                  </p>
                  {p.api_base_url && (
                    <p className="text-[11px] text-gray-500 mt-0.5 truncate">
                      Website / Base URL: <span className="font-mono">{p.api_base_url}</span>
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setViewingBusinessSlug(null)}
                  aria-label="Close modal"
                  className="text-gray-400 hover:text-gray-700 dark:hover:text-white text-sm font-bold cursor-pointer"
                >
                  ✕
                </button>
              </div>

              {/* Business Owners Management */}
              <div className="rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-gray-200 dark:border-slate-700/80 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[11px] font-extrabold uppercase text-gray-600 dark:text-slate-300">
                    Business Owners ({(p.owners || []).length})
                  </span>
                  {p.primary_owner_email && (
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-indigo-700 dark:text-indigo-300">
                      <span>Primary Email: {p.primary_owner_email}</span>
                      <button
                        type="button"
                        title="Copy Primary Email"
                        aria-label="Copy Primary Email"
                        onClick={() => {
                          if (typeof navigator !== "undefined" && navigator.clipboard) {
                            void navigator.clipboard.writeText(p.primary_owner_email || "");
                            setNotice("Primary email copied.");
                          }
                        }}
                        className="p-0.5 rounded hover:bg-indigo-100 dark:hover:bg-indigo-900/50 text-indigo-600 dark:text-indigo-300 cursor-pointer"
                      >
                        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                          <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                        </svg>
                      </button>
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(p.owners || []).map((o) => (
                    <span
                      key={o.user_id}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700"
                    >
                      <span>{o.full_name || o.email}</span>
                      {o.is_primary && (
                        <span className="px-1.5 py-0 rounded-full text-[9px] font-black uppercase bg-indigo-100 text-indigo-800">
                          Primary
                        </span>
                      )}
                      {!o.is_primary && (
                        <button
                          type="button"
                          title="Remove Co-Owner"
                          disabled={removingOwnerKey === `${p.slug}:${o.user_id}`}
                          onClick={() => {
                            setAdminConfirmNotes("");
                            setAdminConfirm({
                              title: `Remove Co-Owner "${o.full_name || o.email}"?`,
                              message: `Revoke Business Co-Owner access for ${o.email} on ${p.name}?`,
                              confirmLabel: "Yes, Remove",
                              tone: "rose",
                              onConfirm: async () => handleRemovePartnerOwner(p.slug, o.user_id),
                            });
                          }}
                          className="text-rose-500 hover:text-rose-700 font-black cursor-pointer disabled:opacity-50"
                        >
                          &times;
                        </button>
                      )}
                    </span>
                  ))}
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <input
                    type="email"
                    value={ownerAssignEmails[p.slug] || ""}
                    onChange={(e) =>
                      setOwnerAssignEmails((prev) => ({ ...prev, [p.slug]: e.target.value }))
                    }
                    placeholder="Assign Business Owner email..."
                    className="flex-1 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    disabled={assigningOwnerSlug === p.slug || !(ownerAssignEmails[p.slug] || "").trim()}
                    onClick={() => void handleAssignPartnerOwner(p.slug)}
                    className="px-3 py-1.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                  >
                    <ButtonLoader busy={assigningOwnerSlug === p.slug} busyText="Adding..." idleText="+ Assign" />
                  </button>
                </div>
              </div>

              {/* Subscription Plan & Feature Overrides */}
              <div className="rounded-xl bg-indigo-50/50 dark:bg-indigo-950/20 border border-indigo-200/80 dark:border-indigo-800/50 p-3 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="text-[11px] font-extrabold uppercase text-indigo-900 dark:text-indigo-200">
                      Subscription Plan &amp; Feature Access
                    </span>
                    <p className="text-[11px] text-gray-600 dark:text-slate-300">
                      Current Plan: <strong>{p.subscription_plan_name || "WhatsFlow Scale"}</strong> ({Object.keys(editingPartnerOverrides).length} custom override(s))
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowPartnerOverrides((v) => !v)}
                    className="px-2.5 py-1 rounded-lg bg-white dark:bg-slate-900 border border-indigo-200 dark:border-indigo-700 text-indigo-700 dark:text-indigo-200 text-[11px] font-bold cursor-pointer"
                  >
                    {showPartnerOverrides ? "Hide Custom Overrides" : "Customize Features"}
                  </button>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={editingPartnerPlan}
                    onChange={(e) => setEditingPartnerPlan(e.target.value)}
                    className="flex-1 min-w-[200px] bg-white dark:bg-slate-900 border border-indigo-200 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs font-bold"
                  >
                    {saasPlanOrder.length > 0 ? (
                      saasPlanOrder.map((tKey) => {
                        const pl = saasPlans?.[tKey];
                        if (!pl) return null;
                        return (
                          <option key={tKey} value={tKey}>
                            {pl.name} (₦{Number(pl.price_ngn || 0).toLocaleString()} / ${Number(pl.price_usd || 0).toLocaleString()}/mo)
                          </option>
                        );
                      })
                    ) : (
                      <option value={editingPartnerPlan}>{p.subscription_plan_name || editingPartnerPlan}</option>
                    )}
                  </select>
                  <button
                    type="button"
                    disabled={savingPartnerPlanSlug === p.slug}
                    onClick={() => void handleSavePartnerPlan(p.slug)}
                    className="px-3.5 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                  >
                    <ButtonLoader
                      busy={savingPartnerPlanSlug === p.slug}
                      busyText="Saving Plan..."
                      idleText="Save Business Plan"
                    />
                  </button>
                </div>
                {showPartnerOverrides && saasFeatureCatalog.length > 0 && (
                  <div className="pt-2 border-t border-indigo-200/70 dark:border-indigo-800/40 space-y-2 max-h-60 overflow-y-auto pr-1">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-bold text-gray-600 dark:text-slate-300">
                        Per-Business Overrides (override plan defaults for {p.name} only)
                      </span>
                      {Object.keys(editingPartnerOverrides).length > 0 && (
                        <button
                          type="button"
                          onClick={() => setEditingPartnerOverrides({})}
                          className="text-rose-600 hover:underline font-bold cursor-pointer"
                        >
                          Clear Overrides
                        </button>
                      )}
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                      {saasFeatureCatalog.map((feat) => {
                        const baseVal = Boolean(saasPlans?.[editingPartnerPlan]?.features?.[feat.key] ?? true);
                        const hasOv = Object.prototype.hasOwnProperty.call(editingPartnerOverrides, feat.key);
                        const ovMode = hasOv ? (editingPartnerOverrides[feat.key] ? "on" : "off") : "inherit";
                        return (
                          <div
                            key={feat.key}
                            className="flex items-center justify-between gap-2 bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-[11px]"
                          >
                            <span className="font-semibold text-gray-800 dark:text-slate-200 truncate" title={feat.description}>
                              {feat.label}
                            </span>
                            <select
                              value={ovMode}
                              onChange={(e) => {
                                const val = e.target.value;
                                setEditingPartnerOverrides((prev) => {
                                  const next = { ...prev };
                                  if (val === "inherit") delete next[feat.key];
                                  else next[feat.key] = val === "on";
                                  return next;
                                });
                              }}
                              className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-md px-1.5 py-0.5 text-[10px] font-bold shrink-0"
                            >
                              <option value="inherit">Plan ({baseVal ? "ON" : "OFF"})</option>
                              <option value="on">Force ON</option>
                              <option value="off">Force OFF</option>
                            </select>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>

              {/* Business Actions */}
              <div className="flex flex-wrap gap-2">
                {p.status === "pending_review" && (
                  <button
                    type="button"
                    disabled={togglingPartnerSlug === p.slug}
                    onClick={() => {
                      setAdminConfirmNotes("");
                      setAdminConfirm({
                        title: `Approve Business "${p.name}"?`,
                        message: `Activate "${p.name}" (${p.slug}) so the Business Owner can sync stores and connect APIs?`,
                        confirmLabel: "Approve Business",
                        tone: "emerald",
                        onConfirm: async () => handlePartnerAction(p.slug, "approve"),
                      });
                    }}
                    className="px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-bold cursor-pointer disabled:opacity-60"
                  >
                    Approve Business
                  </button>
                )}
                {(p.tenants_sync_url || p.api_base_url) && p.status === "active" && (
                  <button
                    type="button"
                    disabled={syncingPartnerSlug === p.slug}
                    onClick={() => void handlePartnerAction(p.slug, "sync")}
                    className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold cursor-pointer disabled:opacity-60"
                  >
                    <ButtonLoader busy={syncingPartnerSlug === p.slug} busyText="Syncing..." idleText="Sync Stores" />
                  </button>
                )}
                <button
                  type="button"
                  disabled={!p.primary_owner_email || resettingVaultSlug === p.slug}
                  title={!p.primary_owner_email ? "Assign a Primary Owner email first" : undefined}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: `Send New Vault Passcode for ${p.name}?`,
                      message: `Generate a fresh Security Vault Passcode and email it strictly to Primary Owner (${p.primary_owner_email || "No email set"})?`,
                      confirmLabel: "Email New Passcode",
                      tone: "indigo",
                      onConfirm: async () => handleResetVaultPasscode(p.slug, p.name),
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader
                    busy={resettingVaultSlug === p.slug}
                    busyText="Sending..."
                    idleText={p.vault_reset_requested ? "Approve Vault Reset" : "Email New Vault Passcode"}
                  />
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setPrimaryOwnerModal({
                      slug: p.slug,
                      name: p.name,
                      currentEmail: p.primary_owner_email || "",
                      newEmail: p.primary_owner_email || "",
                      fullName: p.primary_owner_name || "",
                      updateExistingEmail: Boolean(p.owner_user_id),
                    })
                  }
                  className="px-3 py-1.5 rounded-xl bg-sky-50 dark:bg-sky-950/50 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 text-xs font-bold cursor-pointer"
                >
                  Update Primary Email
                </button>
                <button
                  type="button"
                  disabled={!p.primary_owner_email}
                  title={!p.primary_owner_email ? "Assign a Primary Owner email first" : undefined}
                  onClick={() =>
                    setNotifyOwnerModal({
                      slug: p.slug,
                      name: p.name,
                      ownerEmail: p.primary_owner_email || "",
                      subject: `Important notice regarding ${p.name}`,
                      message: "",
                    })
                  }
                  className="px-3 py-1.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40 text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  Notify Owner
                </button>
                <button
                  type="button"
                  disabled={rotatingSlug === p.slug}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: `Rotate Secret for ${p.name}?`,
                      message: `Generating a new secret will immediately invalidate the previous Secret for "${p.slug}". Update the business app right after.`,
                      confirmLabel: "Rotate Secret",
                      tone: "amber",
                      onConfirm: async () => handlePartnerAction(p.slug, "rotate"),
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={rotatingSlug === p.slug} busyText="Rotating..." idleText="Rotate Secret" />
                </button>
                <button
                  type="button"
                  disabled={togglingPartnerSlug === p.slug}
                  onClick={() => {
                    const pausing = p.status === "active";
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: pausing ? `Pause "${p.name}"?` : `Activate "${p.name}"?`,
                      message: pausing
                        ? `Pausing "${p.slug}" stops external sync/SSO requests from this business.`
                        : `Re-activate "${p.slug}"?`,
                      confirmLabel: pausing ? "Yes, Pause" : "Yes, Activate",
                      tone: pausing ? "amber" : "emerald",
                      onConfirm: async () => handlePartnerAction(p.slug, "toggle", p.status),
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader
                    busy={togglingPartnerSlug === p.slug}
                    busyText="Updating..."
                    idleText={p.status === "active" ? "Pause" : "Activate"}
                  />
                </button>
                <button
                  type="button"
                  disabled={deletingPartnerSlug === p.slug}
                  onClick={() => {
                    setAdminConfirmNotes("");
                    setAdminConfirm({
                      title: `Delete "${p.name}"?`,
                      message: `Permanently delete "${p.slug}"? Sync/SSO integrations using this slug will stop working.`,
                      confirmLabel: "Yes, Delete Business",
                      tone: "rose",
                      onConfirm: async () => {
                        await handlePartnerAction(p.slug, "delete");
                        setViewingBusinessSlug(null);
                      },
                    });
                  }}
                  className="px-3 py-1.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  <ButtonLoader busy={deletingPartnerSlug === p.slug} busyText="Deleting..." idleText="Delete" />
                </button>
              </div>

              {/* Stores Under This Business */}
              <div className="space-y-2 pt-2 border-t border-gray-100 dark:border-slate-800">
                <div className="text-xs font-extrabold text-gray-800 dark:text-slate-100">
                  Stores Under {p.name} ({childStores.length})
                </div>
                {childStores.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 p-4 text-xs text-gray-500 text-center">
                    No stores synced or registered under {p.name} yet.
                  </div>
                ) : (
                  <div className="rounded-xl border border-gray-200 dark:border-slate-700 overflow-hidden">
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-gray-50 dark:bg-slate-800 text-[10px] uppercase text-gray-500 dark:text-slate-300">
                          <tr>
                            <th className="p-2.5">Store</th>
                            <th className="p-2.5">Owner</th>
                            <th className="p-2.5">Plan &amp; Status</th>
                            <th className="p-2.5">Actions</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                          {childStores.map((st) => (
                            <tr key={st.id}>
                              <td className="p-2.5">
                                <div className="font-bold text-gray-900 dark:text-white flex items-center gap-1.5">
                                  <span>#{st.id} {st.name}</span>
                                  {st.is_claimed_by_me && (
                                    <span className="px-1.5 py-0 rounded-full text-[9px] font-black bg-emerald-100 text-emerald-800">
                                      My Store
                                    </span>
                                  )}
                                </div>
                                <div className="text-[10px] text-gray-500 font-mono inline-flex items-center gap-1 mt-0.5">
                                  <span>#{st.store_code}</span>
                                  {st.store_code && (
                                    <button
                                      type="button"
                                      title="Copy Store Code"
                                      aria-label={`Copy Store Code ${st.store_code}`}
                                      onClick={() => {
                                        if (typeof navigator !== "undefined" && navigator.clipboard) {
                                          void navigator.clipboard.writeText(`#${st.store_code}`);
                                          setNotice(`Copied #${st.store_code}`);
                                        }
                                      }}
                                      className="p-0.5 rounded hover:bg-slate-200 dark:hover:bg-slate-700 text-gray-500 hover:text-indigo-600 dark:text-slate-400 dark:hover:text-indigo-300 cursor-pointer"
                                    >
                                      <svg className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                                        <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                                        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                                      </svg>
                                    </button>
                                  )}
                                </div>
                              </td>
                              <td className="p-2.5">
                                <div>{st.owner_name || "Unclaimed"}</div>
                                <div className="text-[10px] text-gray-500 inline-flex items-center gap-1">
                                  <span>{st.owner_email || "Not linked"}</span>
                                  {st.owner_email && (
                                    <button
                                      type="button"
                                      title="Copy Owner Email"
                                      aria-label={`Copy ${st.owner_email}`}
                                      onClick={() => {
                                        if (typeof navigator !== "undefined" && navigator.clipboard) {
                                          void navigator.clipboard.writeText(st.owner_email || "");
                                          setNotice(`Copied ${st.owner_email}`);
                                        }
                                      }}
                                      className="p-0.5 rounded hover:bg-slate-200 dark:hover:bg-slate-700 text-gray-500 hover:text-indigo-600 dark:text-slate-400 dark:hover:text-indigo-300 cursor-pointer"
                                    >
                                      <svg className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                                        <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                                        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                                      </svg>
                                    </button>
                                  )}
                                </div>
                              </td>
                              <td className="p-2.5">
                                <span className="uppercase font-bold">{st.plan_tier}</span> ·{" "}
                                <span className={st.status === "active" && st.ai_enabled ? "text-emerald-700 dark:text-emerald-300 font-bold" : "text-amber-700 dark:text-amber-300 font-bold"}>
                                  {st.status !== "active" ? st.status : st.ai_enabled ? "AI Active" : "Plan Locked"}
                                </span>
                              </td>
                              <td className="p-2.5">
                                <div className="flex flex-wrap gap-1.5">
                                  <button
                                    type="button"
                                    disabled={!canOpenAnyStore}
                                    title={!canOpenAnyStore ? "Disabled in Super Admin Roles & Permissions" : `Open ${st.name}`}
                                    onClick={() => {
                                      if (!canOpenAnyStore) return;
                                      window.location.href = `/?biz=${st.id}`;
                                    }}
                                    className="px-2 py-1 rounded-lg bg-sky-100 dark:bg-sky-950/60 text-sky-800 dark:text-sky-200 font-bold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                                  >
                                    Open Store
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setViewingBusinessSlug(null);
                                      setEditingTenant(st);
                                    }}
                                    className="px-2 py-1 rounded-lg bg-indigo-100 dark:bg-indigo-950/60 text-indigo-800 dark:text-indigo-200 font-bold cursor-pointer"
                                  >
                                    Edit
                                  </button>
                                  {!st.is_claimed_by_me && (
                                    <button
                                      type="button"
                                      onClick={() => setClaimStoreTarget(st)}
                                      className="px-2 py-1 rounded-lg bg-teal-50 dark:bg-teal-950/50 text-teal-800 dark:text-teal-200 border border-teal-200 dark:border-teal-700/50 font-bold cursor-pointer"
                                    >
                                      Mark as My Store
                                    </button>
                                  )}
                                </div>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      <StorePasskeyModal
        open={Boolean(claimStoreTarget)}
        title={`Mark "${claimStoreTarget?.name || "Store"}" as My Store`}
        subtitle="Verify the 6-digit Store OTP so WhatsFlow AI recognizes this store as yours across WhatsApp and your Store Dashboard."
        storeId={claimStoreTarget?.id}
        storeLabel={
          claimStoreTarget
            ? `${claimStoreTarget.name}${claimStoreTarget.store_code ? ` (#${claimStoreTarget.store_code})` : ""}`
            : undefined
        }
        mode="claim"
        confirmLabel="Verify & Mark as Mine"
        onClose={() => setClaimStoreTarget(null)}
        onSuccess={() => {
          setClaimStoreTarget(null);
          void refreshSection(["tenants"]);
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

      {authenticated && (
        <PortalCopilot
          portalScope="admin"
          activeTab={activeTab}
          pagePath="/admin"
        />
      )}
    </div>
  );
}
