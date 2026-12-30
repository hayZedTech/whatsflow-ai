export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

const OWNER_TOKEN_KEY = "whatsflow_owner_token";

export type AppMode = "private" | "demo" | "open_local";

export interface NotificationPrefs {
  notify_login: boolean;
  notify_new_business: boolean;
  notify_business_approved: boolean;
  notify_api_changes: boolean;
  notify_phone_changes: boolean;
  notify_account_security: boolean;
  notify_setup_help: boolean;
}

export interface OwnedPartnerSummary {
  id: number;
  slug: string;
  name: string;
  status: string;
  platform_business_id?: number | null;
}

export interface AuthUser {
  id: number;
  email: string;
  full_name: string;
  phone?: string;
  role: string;
  status?: string;
  email_verified?: boolean;
  is_super_admin?: boolean;
  is_business_owner?: boolean;
  owned_partners?: OwnedPartnerSummary[];
  active_ai_store_count?: number;
  has_only_locked_stores?: boolean;
  upgrade_required_business?: string | null;
  avatar_url?: string | null;
  allowed_store_limit?: number;
  owned_store_count?: number;
  can_create_store?: boolean;
  preferred_ai_tone?: string | null;
  notification_prefs?: NotificationPrefs;
}

export interface AuthStatus {
  app_mode: AppMode;
  auth_enabled: boolean;
  authenticated: boolean;
  demo_available: boolean;
  is_super_admin?: boolean;
  is_business_owner?: boolean;
  owned_partners?: OwnedPartnerSummary[];
  has_super_admin?: boolean;
  admin_whatsapp_number?: string | null;
  platform_info?: {
    developer_name?: string | null;
    support_email?: string | null;
    support_whatsapp?: string | null;
    share_developer_in_ai?: boolean;
    platform_widget_key?: string | null;
  } | null;
  user?: AuthUser | null;
}

export function getOwnerToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(OWNER_TOKEN_KEY);
}

export function setOwnerToken(token: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(OWNER_TOKEN_KEY, token);
}

export function clearOwnerToken(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(OWNER_TOKEN_KEY);
  try {
    window.sessionStorage.removeItem("whatsflow_boot_v1");
    window.sessionStorage.removeItem("whatsflow_biz_boot_v1");
    window.sessionStorage.removeItem("whatsflow_admin_boot_v1");
  } catch {
    // ignore storage errors
  }
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getOwnerToken();
  const headers = new Headers(init.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const url = path.startsWith("http") ? path : `${API_BASE}${path}`;
  const res = await fetch(url, { ...init, headers });
  const isAuthVerifyEndpoint =
    path.includes("/api/v1/auth/login") ||
    path.includes("/pins") ||
    path.includes("/api/v1/account/password") ||
    path.includes("/api/v1/account/email-change") ||
    path.includes("/vault/verify");
  if (res.status === 401 && token && !isAuthVerifyEndpoint) {
    clearOwnerToken();
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("whatsflow:session-expired"));
    }
  }
  return res;
}
