export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

const OWNER_TOKEN_KEY = "whatsflow_owner_token";

export type AppMode = "private" | "demo" | "open_local";

export interface AuthUser {
  id: number;
  email: string;
  full_name: string;
  role: string;
  is_super_admin?: boolean;
  allowed_store_limit?: number;
  owned_store_count?: number;
  can_create_store?: boolean;
}

export interface AuthStatus {
  app_mode: AppMode;
  auth_enabled: boolean;
  authenticated: boolean;
  demo_available: boolean;
  is_super_admin?: boolean;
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
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getOwnerToken();
  const headers = new Headers(init.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const url = path.startsWith("http") ? path : `${API_BASE}${path}`;
  const res = await fetch(url, { ...init, headers });
  if (res.status === 401 && token && !path.includes("/api/v1/auth/login") && !path.includes("/pins")) {
    clearOwnerToken();
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("whatsflow:session-expired"));
    }
  }
  return res;
}
