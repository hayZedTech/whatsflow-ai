"use client";

import React, { useCallback, useEffect, useState } from "react";
import { apiFetch, clearOwnerToken, setOwnerToken } from "../../lib/auth";

interface AdminUser {
  id: number;
  email: string;
  full_name: string;
  role: string;
  status: string;
  allowed_store_limit: number;
  owned_store_count: number;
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
  status: "active" | "suspended";
  monthly_message_limit: number;
  owner_user_id: number | null;
  owner_email: string | null;
  owner_name: string | null;
  has_dedicated_phone: boolean;
  staff_count: number;
  messages_this_month: number;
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
  status: "active" | "paused";
  created_at: string | null;
  tenant_count: number;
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

export default function SuperAdminPage() {
  const [authMode, setAuthMode] = useState<"signin" | "bootstrap" | "passcode">("signin");
  const [authenticated, setAuthenticated] = useState(false);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [bootstrapPasscode, setBootstrapPasscode] = useState("");
  const [bootstrapName, setBootstrapName] = useState("");
  const [bootstrapRole, setBootstrapRole] = useState<"super_admin" | "developer">("super_admin");
  const [passcodeInput, setPasscodeInput] = useState("");

  const [activeTab, setActiveTab] = useState<"platform" | "owners" | "tenants" | "partners">("platform");
  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const [platformBot, setPlatformBot] = useState<PlatformBot | null>(null);
  const [platformBots, setPlatformBots] = useState<PlatformBot[]>([]);
  const [myStores, setMyStores] = useState<MyStoreShortcut[]>([]);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [tenants, setTenants] = useState<TenantStore[]>([]);
  const [partners, setPartners] = useState<PartnerConnector[]>([]);

  // New Partner Connector form & one-time credential reveal
  const [partnerName, setPartnerName] = useState("");
  const [partnerSlugInput, setPartnerSlugInput] = useState("");
  const [partnerApiBase, setPartnerApiBase] = useState("");
  const [partnerTenantsUrl, setPartnerTenantsUrl] = useState("");
  const [partnerWaNumber, setPartnerWaNumber] = useState("");
  const [creatingPartner, setCreatingPartner] = useState(false);
  const [revealedPartnerCreds, setRevealedPartnerCreds] = useState<{
    slug: string;
    name: string;
    sync_secret: string;
    endpoints?: { sync_url?: string; sso_url?: string; widget_config_url?: string; widget_chat_url?: string };
  } | null>(null);
  const [syncingPartnerSlug, setSyncingPartnerSlug] = useState<string | null>(null);
  const [togglingTenantId, setTogglingTenantId] = useState<number | null>(null);

  // Platform bot form
  const [botName, setBotName] = useState("Platform General AI");
  const [botAssistant, setBotAssistant] = useState("Lina");
  const [botOwnerName, setBotOwnerName] = useState("Platform Admin");
  const [botWelcome, setBotWelcome] = useState("");
  const [botSummary, setBotSummary] = useState("");
  const [botEscalations, setBotEscalations] = useState<string[]>([""]);
  const [botSharedPhoneId, setBotSharedPhoneId] = useState("");
  const [botDisplayNumber, setBotDisplayNumber] = useState("");
  const [savingBot, setSavingBot] = useState(false);
  const [faqText, setFaqText] = useState("");
  const [savingFaq, setSavingFaq] = useState(false);

  // Add Admin / Developer Login form
  const [newOwnerEmail, setNewOwnerEmail] = useState("");
  const [newOwnerName, setNewOwnerName] = useState("");
  const [newOwnerPassword, setNewOwnerPassword] = useState("");
  const [newOwnerRole, setNewOwnerRole] = useState<"super_admin" | "developer" | "store_owner">("developer");
  const [creatingUser, setCreatingUser] = useState(false);

  // Inline Legacy Store Link / Code Edit modal
  const [editingTenant, setEditingTenant] = useState<TenantStore | null>(null);
  const [syncingTenants, setSyncingTenants] = useState(false);

  // Direct / Non-Qidvent Business Registration form
  const [directBizName, setDirectBizName] = useState("");
  const [directBizIndustry, setDirectBizIndustry] = useState("retail");
  const [directBizOwnerId, setDirectBizOwnerId] = useState("");
  const [directBizCode, setDirectBizCode] = useState("");
  const [creatingDirectBiz, setCreatingDirectBiz] = useState(false);

  const populateBotForm = useCallback((bot: PlatformBot | null) => {
    setPlatformBot(bot);
    if (!bot) return;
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
  }, []);

  const loadAdminData = useCallback(async () => {
    setCheckingAuth(true);
    setErrorMsg("");
    try {
      const ovRes = await apiFetch("/api/v1/admin/overview");
      if (ovRes.status === 401 || ovRes.status === 403) {
        setAuthenticated(false);
        setCheckingAuth(false);
        return;
      }
      if (!ovRes.ok) throw new Error(`Failed loading admin overview (HTTP ${ovRes.status})`);
      const ovData = await ovRes.json();
      setAuthenticated(true);
      setStats(ovData.stats || null);
      setMyStores(Array.isArray(ovData.my_stores) ? ovData.my_stores : []);
      const allBots: PlatformBot[] = Array.isArray(ovData.platform_bots)
        ? ovData.platform_bots
        : ovData.platform_bot
        ? [ovData.platform_bot]
        : [];
      setPlatformBots(allBots);
      const bot: PlatformBot | null = allBots[0] || ovData.platform_bot || null;
      populateBotForm(bot);
      const [uRes, tRes, pRes] = await Promise.all([
        apiFetch("/api/v1/admin/users"),
        apiFetch("/api/v1/admin/tenants"),
        apiFetch("/api/v1/admin/partners"),
      ]);
      if (uRes.ok) setUsers(await uRes.json());
      if (tRes.ok) setTenants(await tRes.json());
      if (pRes.ok) setPartners(await pRes.json());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load admin console");
    } finally {
      setCheckingAuth(false);
    }
  }, [populateBotForm]);

  useEffect(() => {
    void loadAdminData();
  }, [loadAdminData]);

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
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: botName.trim() || "Platform General AI",
          industry: "software_saas",
          ai_tone: "formal",
          welcome_message: botWelcome.trim() || "Hello! Welcome to our platform assistant. How can we help your business today?",
          escalation_phone: botEscalations.map((s) => s.trim()).filter(Boolean).slice(0, 5).join(", ") || null,
          whatsapp_phone_id: botSharedPhoneId.trim() || null,
          whatsapp_display_number: botDisplayNumber.trim() || "",
          payment_mode: "paystack",
          assistant_name: botAssistant.trim() || "Lina",
          owner_name: botOwnerName.trim() || "Platform Admin",
          business_summary: botSummary.trim() || null,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed saving Platform Assistant settings");
      setPlatformBot(data);
      setBotSharedPhoneId("");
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
      const res = await apiFetch(`/api/v1/businesses/${platformBot.id}/catalog/text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: "platform_faq.txt", raw_text: faqText.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed saving Platform FAQ");
      setFaqText("");
      setNotice("Platform FAQ knowledge updated cleanly.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setSavingFaq(false);
    }
  }

  async function handleCreateUser(e: React.FormEvent) {
    e.preventDefault();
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
          password: newOwnerPassword,
          role: newOwnerRole,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed creating user");
      setNewOwnerEmail("");
      setNewOwnerName("");
      setNewOwnerPassword("");
      setNotice(`Added ${data.user.email} (${data.user.role}).`);
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setCreatingUser(false);
    }
  }

  async function handleCreateDirectBusiness(e: React.FormEvent) {
    e.preventDefault();
    if (!directBizName.trim()) return;
    setCreatingDirectBiz(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/admin/tenants", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: directBizName.trim(),
          industry: directBizIndustry || "retail",
          owner_user_id: directBizOwnerId ? Number(directBizOwnerId) : null,
          store_code: directBizCode.trim() || undefined,
          plan_tier: "growth",
          ai_enabled: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed registering direct business");
      setDirectBizName("");
      setDirectBizCode("");
      setDirectBizOwnerId("");
      setNotice(`Registered direct business "${data.name}" (#${data.store_code}).`);
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed registering business");
    } finally {
      setCreatingDirectBiz(false);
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
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed creating Partner Connector");
    } finally {
      setCreatingPartner(false);
    }
  }

  async function handlePartnerAction(
    slug: string,
    action: "sync" | "rotate" | "toggle" | "delete",
    currentStatus?: "active" | "paused"
  ) {
    setErrorMsg("");
    setNotice("");
    try {
      if (action === "sync") {
        setSyncingPartnerSlug(slug);
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}/sync`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Sync failed");
        setNotice(data.skipped ? data.reason : `Synced ${data.synced ?? 0} workspace(s) from ${slug}.`);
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
      } else if (action === "toggle") {
        const nextStatus = currentStatus === "active" ? "paused" : "active";
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: nextStatus }),
        });
        if (!res.ok) throw new Error("Failed updating partner status");
        setNotice(`Partner "${slug}" is now ${nextStatus}.`);
      } else if (action === "delete") {
        const res = await apiFetch(`/api/v1/admin/partners/${encodeURIComponent(slug)}`, { method: "DELETE" });
        if (!res.ok) throw new Error("Failed removing partner");
        setNotice(`Removed Partner Connector "${slug}".`);
      }
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Partner action failed");
    } finally {
      setSyncingPartnerSlug(null);
    }
  }

  async function handleSyncFromQidvent() {
    setSyncingTenants(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch("/api/v1/admin/sync-qidvent", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed syncing stores from Qidvent");
      if (data.skipped) {
        setErrorMsg(data.reason || "Qidvent sync is not configured yet.");
      } else {
        setNotice(`Synced ${data.synced ?? 0} store(s) directly from Qidvent.`);
      }
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setSyncingTenants(false);
    }
  }

  async function handleQuickTenantPatch(
    bizId: number,
    patch: Partial<{
      name: string;
      owner_user_id: number;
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
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    } finally {
      setTogglingTenantId(null);
    }
  }

  async function handleUpdateUserPatch(
    userId: number,
    patch: Partial<{ status: string; allowed_store_limit: number; role: string }>
  ) {
    setErrorMsg("");
    setNotice("");
    try {
      const res = await apiFetch(`/api/v1/admin/users/${userId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed updating user");
      setNotice(`Updated ${data.email}.`);
      await loadAdminData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Update failed");
    }
  }

  if (checkingAuth) {
    return (
      <div className="min-h-screen bg-slate-950 text-white flex items-center justify-center text-sm font-semibold">
        Loading WhatsFlow AI Admin Console...
      </div>
    );
  }

  if (!authenticated) {
    return (
      <div className="min-h-screen bg-slate-950 text-white flex items-center justify-center p-4">
        <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-3xl p-6 sm:p-7 space-y-5 shadow-2xl">
          <div>
            <span className="inline-block text-[10px] font-extrabold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 mb-2">
              WhatsFlow Platform Control
            </span>
            <h1 className="text-xl font-black text-white">Super Admin &amp; Developer Console</h1>
            <p className="text-xs text-slate-400 mt-1">
              Manage WhatsFlow AI workspaces, onboard businesses across any industry, and oversee connectors.
            </p>
          </div>

          <div className="grid grid-cols-3 bg-slate-800 rounded-xl p-1 text-[11px] font-bold">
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
                  authMode === t.id ? "bg-slate-950 text-indigo-300" : "text-slate-300"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <form onSubmit={handleAdminAuth} className="space-y-3">
            {authMode === "passcode" ? (
              <div>
                <label className="block text-xs font-bold text-slate-200 mb-1">Owner / Admin Passcode</label>
                <input
                  type="password"
                  required
                  value={passcodeInput}
                  onChange={(e) => setPasscodeInput(e.target.value)}
                  className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white"
                  placeholder="Enter server passcode..."
                />
              </div>
            ) : (
              <>
                {authMode === "bootstrap" && (
                  <>
                    <div>
                      <label className="block text-xs font-bold text-slate-200 mb-1">Server Bootstrap Passcode</label>
                      <input
                        type="password"
                        required
                        value={bootstrapPasscode}
                        onChange={(e) => setBootstrapPasscode(e.target.value)}
                        className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white"
                        placeholder="Server OWNER_PASSCODE"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-xs font-bold text-slate-200 mb-1">Full Name</label>
                        <input
                          type="text"
                          required
                          value={bootstrapName}
                          onChange={(e) => setBootstrapName(e.target.value)}
                          className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white"
                          placeholder="Platform Owner"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-bold text-slate-200 mb-1">Role</label>
                        <select
                          value={bootstrapRole}
                          onChange={(e) => setBootstrapRole(e.target.value as "super_admin" | "developer")}
                          className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white"
                        >
                          <option value="super_admin">Super Admin</option>
                          <option value="developer">Developer</option>
                        </select>
                      </div>
                    </div>
                  </>
                )}
                <div>
                  <label className="block text-xs font-bold text-slate-200 mb-1">Admin / Developer Email</label>
                  <input
                    type="email"
                    required
                    value={loginEmail}
                    onChange={(e) => setLoginEmail(e.target.value)}
                    className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white"
                    placeholder="admin@whatsflow.ai"
                  />
                </div>
                <div>
                  <label className="block text-xs font-bold text-slate-200 mb-1">Password</label>
                  <input
                    type="password"
                    required
                    value={loginPassword}
                    onChange={(e) => setLoginPassword(e.target.value)}
                    className="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white"
                  />
                </div>
              </>
            )}

            {authError && (
              <div className="rounded-xl bg-rose-950/60 border border-rose-500/40 px-3 py-2 text-xs text-rose-200 font-semibold">
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={authBusy}
              className="w-full py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-extrabold text-sm cursor-pointer disabled:opacity-50"
            >
              {authBusy ? "Authenticating..." : authMode === "bootstrap" ? "Create Super Admin" : "Enter Admin Console"}
            </button>
            <div className="text-center pt-1">
              <a href="/" className="text-xs text-slate-400 hover:text-white">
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
            <h1 className="text-lg font-black">WhatsFlow AI Super Admin &amp; Developer Console</h1>
          </div>
          <div className="flex items-center gap-2">
            {myStores.length > 0 && (
              <a
                href="/"
                className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold"
              >
                Switch to My Store ({myStores[0].name})
              </a>
            )}
            {myStores.length === 0 && (
              <a
                href="/"
                className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold border border-gray-200 dark:border-slate-700"
              >
                Business Portal
              </a>
            )}
            <button
              type="button"
              onClick={() => {
                clearOwnerToken();
                setAuthenticated(false);
              }}
              className="px-3 py-1.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-200 border border-rose-200 dark:border-rose-500/30 text-xs font-bold cursor-pointer"
            >
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto p-4 sm:p-6 space-y-5">
        {stats && (
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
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

        <div className="flex flex-wrap gap-2">
          {[
            { id: "platform" as const, label: "Platform General AI" },
            { id: "tenants" as const, label: `All Businesses (${tenants.length})` },
            { id: "partners" as const, label: `Partner Connectors (${partners.length})` },
            { id: "owners" as const, label: `Users & Admins (${users.length})` },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-4 py-2 rounded-xl text-xs font-extrabold cursor-pointer transition ${
                activeTab === t.id
                  ? "bg-indigo-600 text-white"
                  : "bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-800 text-gray-700 dark:text-slate-200"
              }`}
            >
              {t.label}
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
                        className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
                      >
                        {syncingPartnerSlug === p.slug ? `Syncing ${p.name}...` : `Sync Stores (${p.name})`}
                      </button>
                    ))}
                </div>
              </div>
            )}

            <form
              onSubmit={handleCreateDirectBusiness}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-extrabold uppercase tracking-wide text-gray-800 dark:text-slate-100">
                    Register New Business Workspace
                  </h3>
                  <p className="text-[11px] text-gray-500 dark:text-slate-400">
                    Onboard clinics, real estate agencies, salons, logistics firms, restaurants, pharmacies, retail shops, or enterprise teams onto WhatsFlow AI. Create the owner first under Users &amp; Admins if needed.
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-5 gap-2">
                <input
                  required
                  value={directBizName}
                  onChange={(e) => setDirectBizName(e.target.value)}
                  placeholder="Business Name *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <select
                  value={directBizIndustry}
                  onChange={(e) => setDirectBizIndustry(e.target.value)}
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="retail">Retail &amp; E-Commerce</option>
                  <option value="healthcare">Healthcare &amp; Clinics</option>
                  <option value="real_estate">Real Estate &amp; Property</option>
                  <option value="logistics">Logistics &amp; Delivery</option>
                  <option value="finance">Banks, Fintech &amp; Insurance</option>
                  <option value="food">Restaurants &amp; Hospitality</option>
                  <option value="services">Professional Services</option>
                </select>
                <select
                  value={directBizOwnerId}
                  onChange={(e) => setDirectBizOwnerId(e.target.value)}
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="">Assign Owner (Optional)</option>
                  {users.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.full_name || u.email} ({u.email})
                    </option>
                  ))}
                </select>
                <input
                  value={directBizCode}
                  onChange={(e) => setDirectBizCode(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))}
                  placeholder="#CODE (auto if blank)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <button
                  type="submit"
                  disabled={creatingDirectBiz}
                  className="bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl px-4 py-2 text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  {creatingDirectBiz ? "Adding..." : "+ Register Business"}
                </button>
              </div>
            </form>

            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                  <tr>
                    <th className="p-3">Business &amp; #Code</th>
                    <th className="p-3">Owner</th>
                    <th className="p-3">Source / Plan</th>
                    <th className="p-3">AI Eligibility</th>
                    <th className="p-3">Directory</th>
                    <th className="p-3">Usage (Mo)</th>
                    <th className="p-3">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                  {tenants.map((t) => {
                    const isSyncedPartner = Boolean(t.external_store_id);
                    const partnerBadge = t.partner_slug || (isSyncedPartner ? "partner" : "Direct");
                    return (
                    <tr key={t.id}>
                      <td className="p-3">
                        <div className="font-bold text-gray-900 dark:text-white">
                          #{t.id} {t.name}
                        </div>
                        <div className="text-[11px] text-gray-500 font-mono">
                          Code: #{t.store_code} {t.industry ? `| ${t.industry}` : ""} {t.external_store_id ? `| ${partnerBadge} #${t.external_store_id}` : ""}
                        </div>
                      </td>
                      <td className="p-3">
                        <div>{t.owner_name || "Unclaimed"}</div>
                        <div className="text-[11px] text-gray-500">{t.owner_email || "Not linked yet"}</div>
                      </td>
                      <td className="p-3">
                        <div className="flex flex-wrap items-center gap-1">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                              isSyncedPartner
                                ? "bg-indigo-100 text-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-200"
                                : "bg-teal-100 text-teal-800 dark:bg-teal-950/60 dark:text-teal-200"
                            }`}
                          >
                            {isSyncedPartner ? partnerBadge : "Direct"}
                          </span>
                          <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 uppercase text-[10px] font-bold">
                            {t.plan_tier}
                          </span>
                        </div>
                      </td>
                      <td className="p-3">
                        <span
                          className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${
                            t.ai_enabled && t.status === "active"
                              ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                              : "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
                          }`}
                        >
                          {t.status !== "active"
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
                        <div>
                          {t.messages_this_month} msgs
                        </div>
                        <div className="text-[11px] text-gray-500">{t.staff_count} staff</div>
                      </td>
                      <td className="p-3">
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => setEditingTenant(t)}
                            className="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-200 font-bold cursor-pointer"
                          >
                            Link Owner / #Code
                          </button>
                          {!isSyncedPartner && (
                            <button
                              type="button"
                              onClick={() =>
                                void handleQuickTenantPatch(t.id, {
                                  ai_enabled: !t.ai_enabled,
                                })
                              }
                              className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-200 font-bold cursor-pointer"
                            >
                              {t.ai_enabled ? "Disable AI" : "Enable AI"}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={togglingTenantId === t.id}
                            onClick={() =>
                              void handleQuickTenantPatch(t.id, {
                                status: t.status === "active" ? "suspended" : "active",
                              })
                            }
                            className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 font-bold cursor-pointer disabled:opacity-50"
                          >
                            {togglingTenantId === t.id
                              ? t.status === "active"
                                ? "Pausing..."
                                : "Resuming..."
                              : t.status === "active"
                              ? "Pause"
                              : "Resume"}
                          </button>
                        </div>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="bg-slate-100/80 dark:bg-slate-900/60 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5 text-xs text-gray-700 dark:text-slate-300 flex flex-wrap items-center justify-between gap-3">
              <div className="max-w-2xl">
                <strong>Multi-Partner SaaS Connectors:</strong> Manage external SaaS platforms and marketplace integrations under <strong>Partner Connectors</strong> with zero server `.env` edits.
              </div>
              <button
                type="button"
                onClick={() => setActiveTab("partners")}
                className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold cursor-pointer whitespace-nowrap"
              >
                Open Partner Connectors
              </button>
            </div>
          </div>
        )}

        {/* TAB 3: PLATFORM ADMINS & SYNCED USERS */}
        {activeTab === "owners" && (
          <div className="space-y-4">
            <form
              onSubmit={handleCreateUser}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
            >
              <div>
                <h2 className="text-sm font-extrabold">Add Super Admin, Developer, or Business Owner Login</h2>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Add team logins (Developer / Super Admin) or Direct Business Owners. Qidvent store owners also sync automatically when active.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-5 gap-2.5">
                <input
                  type="email"
                  required
                  value={newOwnerEmail}
                  onChange={(e) => setNewOwnerEmail(e.target.value)}
                  placeholder="Email Address *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <input
                  required
                  value={newOwnerName}
                  onChange={(e) => setNewOwnerName(e.target.value)}
                  placeholder="Full Name *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <input
                  type="password"
                  required
                  minLength={6}
                  value={newOwnerPassword}
                  onChange={(e) => setNewOwnerPassword(e.target.value)}
                  placeholder="Password (min 6) *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <select
                  value={newOwnerRole}
                  onChange={(e) => setNewOwnerRole(e.target.value as "super_admin" | "developer" | "store_owner")}
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                >
                  <option value="developer">Developer</option>
                  <option value="super_admin">Super Admin</option>
                  <option value="store_owner">Direct Business Owner</option>
                </select>
                <button
                  type="submit"
                  disabled={creatingUser}
                  className="bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl px-4 py-2 text-xs font-extrabold cursor-pointer disabled:opacity-50"
                >
                  {creatingUser ? "Saving..." : "+ Add User"}
                </button>
              </div>
            </form>

            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-gray-50 dark:bg-slate-800/70 text-[11px] uppercase text-gray-500 dark:text-slate-300">
                  <tr>
                    <th className="p-3">User</th>
                    <th className="p-3">Role</th>
                    <th className="p-3">Linked Stores</th>
                    <th className="p-3">Status</th>
                    <th className="p-3">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-slate-800">
                  {users.map((u) => (
                    <tr key={u.id}>
                      <td className="p-3">
                        <div className="font-bold">{u.full_name}</div>
                        <div className="text-[11px] text-gray-500">{u.email}</div>
                      </td>
                      <td className="p-3 uppercase font-bold text-[11px]">{u.role}</td>
                      <td className="p-3">
                        {u.owned_store_count} store(s)
                      </td>
                      <td className="p-3">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${
                            u.status === "active"
                              ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                              : "bg-rose-100 text-rose-800"
                          }`}
                        >
                          {u.status}
                        </span>
                      </td>
                      <td className="p-3 flex gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            void handleUpdateUserPatch(u.id, {
                              status: u.status === "active" ? "suspended" : "active",
                            })
                          }
                          className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 font-bold cursor-pointer"
                        >
                          {u.status === "active" ? "Suspend" : "Activate"}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 4: MULTI-PARTNER SAAS CONNECTORS */}
        {activeTab === "partners" && (
          <div className="space-y-4">
            <div className="bg-indigo-50 dark:bg-indigo-950/40 rounded-2xl border border-indigo-200 dark:border-indigo-500/30 p-4 text-xs text-indigo-900 dark:text-indigo-200">
              <strong>Multi-Partner SaaS Connectors (Zero .env Edits Needed):</strong> Connect any external SaaS platform, marketplace, or ERP (POS software, clinic SaaS, booking platforms, e-commerce builders) to provision stores, enable SSO login, and embed a Platform AI + Store Switcher widget directly using database-stored secrets.
            </div>

            {revealedPartnerCreds && (
              <div className="rounded-2xl border border-emerald-300 dark:border-emerald-500/50 bg-emerald-50 dark:bg-emerald-950/40 p-4 space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <strong className="text-emerald-900 dark:text-emerald-200">
                    Partner Integration Credentials for {revealedPartnerCreds.name} ({revealedPartnerCreds.slug})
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
                  Share these credentials once with the partner&apos;s server. Nothing needs to be added to WhatsFlow&apos;s Render `.env`.
                </p>
                <div className="bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/30 rounded-xl p-3 font-mono text-[11px] space-y-1 overflow-x-auto">
                  <div>PARTNER_SLUG={revealedPartnerCreds.slug}</div>
                  <div>PARTNER_SECRET={revealedPartnerCreds.sync_secret}</div>
                  <div>SYNC_ENDPOINT=/api/v1/partners/{revealedPartnerCreds.slug}/sync</div>
                  <div>SSO_ENDPOINT=/api/v1/partners/{revealedPartnerCreds.slug}/sso</div>
                  <div>SSO_LAUNCH_URL=https://whatsflow-ai-auto.vercel.app/?sso=&lt;token&gt;&amp;partner={revealedPartnerCreds.slug}</div>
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
                  + Register SaaS Partner Connector
                </h3>
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  Automatically creates an isolated Platform AI workspace and a signed Partner Secret in Postgres.
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-5 gap-2">
                <input
                  required
                  value={partnerName}
                  onChange={(e) => setPartnerName(e.target.value)}
                  placeholder="Platform Name (e.g. Acme POS) *"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                />
                <input
                  value={partnerSlugInput}
                  onChange={(e) => setPartnerSlugInput(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""))}
                  placeholder="Slug (e.g. acmepos)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <input
                  value={partnerApiBase}
                  onChange={(e) => setPartnerApiBase(e.target.value)}
                  placeholder="Partner Base URL (https://...)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <input
                  value={partnerTenantsUrl}
                  onChange={(e) => setPartnerTenantsUrl(e.target.value)}
                  placeholder="Tenants Pull URL (Optional)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
                <input
                  value={partnerWaNumber}
                  onChange={(e) => setPartnerWaNumber(e.target.value)}
                  placeholder="AI Bot WhatsApp No. (Optional)"
                  title="Registered Meta WhatsApp AI number for Continue on WhatsApp (not personal escalation number)"
                  className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono"
                />
              </div>
              <button
                type="submit"
                disabled={creatingPartner}
                className="bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl px-4 py-2 text-xs font-extrabold cursor-pointer disabled:opacity-50"
              >
                {creatingPartner ? "Creating..." : "+ Create Partner Connector & Generate Secret"}
              </button>
            </form>

            <div className="grid sm:grid-cols-2 gap-3">
              {partners.length === 0 ? (
                <div className="sm:col-span-2 bg-white dark:bg-slate-900 rounded-2xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500">
                  No DB Partner Connectors registered yet. Register any SaaS partner above (including Qidvent if you want to manage its key in DB instead of env).
                </div>
              ) : (
                partners.map((p) => (
                  <div
                    key={p.id}
                    className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-extrabold text-sm">{p.name}</span>
                          <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 font-mono text-[10px] font-bold">
                            {p.slug}
                          </span>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                              p.status === "active"
                                ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                                : "bg-amber-100 text-amber-800"
                            }`}
                          >
                            {p.status}
                          </span>
                        </div>
                        <p className="text-[11px] text-gray-500 font-mono mt-0.5">
                          Secret: {p.secret_preview} | {p.tenant_count} synced store(s)
                        </p>
                      </div>
                    </div>
                    {p.api_base_url && (
                      <div className="text-[11px] text-gray-500 truncate">
                        Base URL: <span className="font-mono">{p.api_base_url}</span>
                      </div>
                    )}
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {(p.tenants_sync_url || p.api_base_url) && (
                        <button
                          type="button"
                          disabled={syncingPartnerSlug === p.slug}
                          onClick={() => void handlePartnerAction(p.slug, "sync")}
                          className="px-2.5 py-1 rounded-lg bg-indigo-600 text-white text-[11px] font-bold cursor-pointer disabled:opacity-50"
                        >
                          {syncingPartnerSlug === p.slug ? "Syncing..." : "Sync Stores"}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handlePartnerAction(p.slug, "rotate")}
                        className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 text-[11px] font-bold cursor-pointer"
                      >
                        Rotate Secret
                      </button>
                      <button
                        type="button"
                        onClick={() => void handlePartnerAction(p.slug, "toggle", p.status)}
                        className="px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 text-[11px] font-bold cursor-pointer"
                      >
                        {p.status === "active" ? "Pause" : "Activate"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handlePartnerAction(p.slug, "delete")}
                        className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 text-[11px] font-bold cursor-pointer"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* TAB 5: PLATFORM GENERAL AI */}
        {activeTab === "platform" && platformBot && (
          <div className="space-y-4">
            {platformBots.length > 1 && (
              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3 flex flex-wrap items-center gap-2 text-xs">
                <span className="font-bold text-gray-600 dark:text-slate-300">Configure Assistant:</span>
                {platformBots.map((pb) => (
                  <button
                    key={pb.id}
                    type="button"
                    onClick={() => populateBotForm(pb)}
                    className={`px-3 py-1.5 rounded-xl font-bold cursor-pointer transition ${
                      platformBot.id === pb.id
                        ? "bg-indigo-600 text-white"
                        : "bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200"
                    }`}
                  >
                    {pb.name} {pb.partner_slug ? `(${pb.partner_slug})` : ""}
                  </button>
                ))}
              </div>
            )}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <form
              onSubmit={handleSavePlatformBot}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
            >
              <div>
                <h2 className="text-sm font-extrabold">Platform General Assistant</h2>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Answers prospective clients and general inquiries on the shared gateway. Never sees private tenant sales, patients, or customers.
                </p>
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">Bot Name</label>
                  <input
                    value={botName}
                    onChange={(e) => setBotName(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold mb-1">Assistant Persona</label>
                  <input
                    value={botAssistant}
                    onChange={(e) => setBotAssistant(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold mb-1">App Owner Name</label>
                  <input
                    value={botOwnerName}
                    onChange={(e) => setBotOwnerName(e.target.value)}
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
                        <input
                          value={num}
                          onChange={(e) => {
                            const val = e.target.value;
                            setBotEscalations((prev) => prev.map((v, i) => (i === idx ? val : v)));
                          }}
                          placeholder="+1415..., +447..., +23480..."
                          className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs"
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
                  <input
                    value={botDisplayNumber}
                    onChange={(e) => setBotDisplayNumber(e.target.value)}
                    placeholder="e.g. +1415..., +447..., +23480..."
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                  />
                </div>
              </div>
              <button
                type="submit"
                disabled={savingBot}
                className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
              >
                {savingBot ? "Saving..." : "Save Platform AI"}
              </button>
            </form>

            <form
              onSubmit={handleUploadPlatformFaq}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
            >
              <h2 className="text-sm font-extrabold">Add Platform Pricing &amp; Onboarding FAQ</h2>
              <p className="text-xs text-gray-500 dark:text-slate-400">
                Paste pricing plans, setup instructions, or FAQs here for prospects chatting on WhatsApp.
              </p>
              <textarea
                rows={10}
                value={faqText}
                onChange={(e) => setFaqText(e.target.value)}
                placeholder="Example: Starter Plan ($29/mo or NGN 10,000/mo)... Growth Plan includes AI & Webhook automation..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
              />
              <button
                type="submit"
                disabled={savingFaq || faqText.trim().length < 10}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-50"
              >
                {savingFaq ? "Indexing..." : "Index Platform FAQ"}
              </button>
            </form>
          </div>
          </div>
        )}
      </main>

      {editingTenant && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/70 flex items-center justify-center p-4"
          onClick={() => setEditingTenant(null)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-5 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-sm font-extrabold">Edit Store #{editingTenant.id}</h3>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Store Name</label>
              <input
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
                onClick={() => setEditingTenant(null)}
                className="px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() =>
                  void handleQuickTenantPatch(editingTenant.id, {
                    name: editingTenant.name,
                    owner_user_id: editingTenant.owner_user_id ?? undefined,
                    store_code: editingTenant.store_code,
                  })
                }
                className="px-4 py-1.5 rounded-xl bg-indigo-600 text-white text-xs font-extrabold cursor-pointer"
              >
                Save Changes
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
