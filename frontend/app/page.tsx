"use client";

import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import ResponsiveMobileCard, { MobileCardBadge } from "../components/ResponsiveMobileCard";
import Pagination from "../components/Pagination";
import LockScreen from "../components/LockScreen";
import AccountSettingsModal from "../components/AccountSettingsModal";
import PasswordInput from "../components/PasswordInput";
import FileUploadDropzone from "../components/FileUploadDropzone";
import UserProfileMenu from "../components/UserProfileMenu";
import VoiceCallsTab from "../components/VoiceCallsTab";
import MessageLogPanel from "../components/MessageLogPanel";
import AutomationControlsCard from "../components/AutomationControlsCard";
import { StorePasskeyModal } from "../components/StorePasskeyModal";
import ExportModal from "../components/ExportModal";
import PortalCopilot from "../components/PortalCopilot";
import type { ExportDataset } from "../lib/exportUtils";
import {
  ButtonLoader,
  CardGridSkeleton,
  SectionSyncBadge,
  Spinner,
  TableSectionSkeleton,
} from "../components/Loaders";
import { API_BASE, AuthStatus, apiFetch, clearOwnerToken, getOwnerToken, setOwnerToken } from "../lib/auth";
import {
  AlertVariant,
  ConfirmAlertModal,
  ConfirmDialogOptions,
  emitPopupAlert,
  emitToastAlert,
} from "../components/AlertSystem";

type TabId = "chat" | "voice" | "orders" | "catalog" | "staff" | "messages" | "connect";

// Live Voice AI (SIP / LiveKit / Modal) is paused until paid telephony/GPU keys are configured;
// Voice Note recording & transcription inside WhatsApp and Web Chatbox remain live.
const LIVE_VOICE_AI_ENABLED = false;

type AiTone =
  | "friendly_lagos"
  | "playful"
  | "informal"
  | "formal"
  | "concise"
  | "luxury"
  | "developer_technical";

type PaymentMode =
  | "bank_transfer"
  | "paystack"
  | "flutterwave"
  | "paystack_and_transfer"
  | "cash_on_delivery";

interface Business {
  id: number;
  name: string;
  industry: string;
  has_whatsapp_phone?: boolean;
  whatsapp_phone_id: string | null;
  welcome_message: string;
  ai_tone?: AiTone;
  escalation_phone?: string | null;
  payment_mode?: PaymentMode;
  bank_details?: string | null;
  assistant_name?: string | null;
  business_summary?: string | null;
  escalation_stages?: string | null;
  auto_remind_hours?: number;
  live_products_url?: string | null;
  live_sales_url?: string | null;
  has_live_api_key?: boolean;
  live_api_sources?: LiveApiSource[];
  live_api_auth_type?: "x_api_key" | "bearer" | "custom_header" | "none";
  live_api_auth_header?: string | null;
  webhook_url?: string | null;
  has_webhook_secret?: boolean;
  widget_key?: string | null;
  has_staff_pin?: boolean;
  has_developer_pin?: boolean;
  owner_name?: string | null;
  store_code?: string | null;
  external_store_id?: string | null;
  whatsapp_display_number?: string | null;
  plan_tier?: string | null;
  ai_enabled?: boolean;
  is_platform_bot?: boolean;
  status?: string;
  approval_escalated?: boolean;
  partner_slug?: string | null;
  partner_name?: string | null;
  is_partner_store?: boolean;
  admin_support_view?: boolean;
  subscription_plan?: string | null;
  subscription_plan_name?: string | null;
  enabled_features?: Record<string, boolean>;
}

interface StaffMember {
  id: number;
  full_name: string;
  phone: string;
  role: string;
  created_at: string | null;
  branch_name?: string | null;
}

interface LiveFacility {
  id?: string | number | null;
  name: string;
  type: string;
  location?: string;
  phone?: string;
  is_main?: boolean;
  status?: string;
}

interface LiveApiSource {
  name: string;
  url: string;
  description?: string;
  public_read?: boolean;
}

const SENSITIVE_CUSTOMER_TABLES = new Set([
  "sales",
  "sale_items",
  "customers",
  "invoices",
  "orders",
  "deliveries",
  "staff",
  "users",
  "patients",
  "payments",
  "transactions",
  "receipts",
  "expenses",
  "stock_transfers",
  "cashier_shifts",
  "returns",
  "suppliers",
  "payroll",
]);

const ESCALATION_STAGE_OPTIONS: { key: string; label: string; hint: string }[] = [
  { key: "serious_buyer", label: "Serious Buyer / Order Confirmed", hint: "Alert when a customer confirms an order or is ready to pay" },
  { key: "urgent_or_complaint", label: "Urgent Issue / Complaint", hint: "Alert on damaged goods, refund requests, or urgent issues" },
  { key: "human_requested", label: "Customer Asks for a Human", hint: "Alert when the customer asks to speak to a person or manager" },
  { key: "unknown_info", label: "Missing Info / Out of Catalog", hint: "Alert when a customer asks for something not in your catalog" },
];

const KNOWLEDGE_TEMPLATES: { label: string; filename: string; content: string }[] = [
  {
    label: "Price List & Stock",
    filename: "price_list.txt",
    content: `Products & Current Prices:
- Product 1 (Variant/Size): NGN 00,000 (In Stock)
- Product 2 (Variant/Size): NGN 00,000 (In Stock)
- Warranty / Guarantee: e.g. 6-month replacement warranty covering factory defects.`,
  },
  {
    label: "Delivery, Pickup & Hours",
    filename: "delivery_and_hours.txt",
    content: `Delivery & Pickup Information:
- Same-day local delivery: 5,000 (for orders placed before 3:00 PM).
- Nationwide / Regional shipping: 2 to 3 business days, fee depends on location.
- Store Pickup Address: Shop 12, Main Street Plaza.
- Opening Hours: Monday to Saturday, 9:00 AM to 6:00 PM.`,
  },
  {
    label: "Services & FAQs",
    filename: "services_and_faq.txt",
    content: `What We Do & Other Services:
- Primary Sales: List what you sell (e.g. flagship phones, audio gear, accessories).
- Extra Services: e.g. device trade-ins, repairs, corporate bulk supply, gift wrapping.
- Common Questions: Yes, all items can be inspected on delivery or at pickup before final payment.`,
  },
  {
    label: "Policies & Bulk Orders",
    filename: "policies_and_bulk.txt",
    content: `Store Policies & Wholesale:
- Return / Exchange Policy: 7-day return window if sealed or factory defect is found.
- Bulk / Reseller Discounts: Available from 5+ units upward.
- Payment Rules: Bank transfer, online card checkout, or Pay on Delivery where supported.`,
  },
];

interface Analytics {
  total_orders: number;
  paid_revenue: number;
  pending_revenue: number;
  pending_orders: number;
  completed_orders: number;
  total_messages: number;
  unique_customers: number;
  catalog_sources: number;
  conversion_rate: number;
}

interface ConversationSummary {
  customer_phone: string;
  last_message: string;
  last_role: string;
  last_message_at: string | null;
  message_count: number;
  customer_name: string | null;
  order_count: number;
  ai_paused?: boolean;
}

interface EscalationItem {
  id: number;
  customer_phone: string;
  stage: string;
  stage_label: string | null;
  question: string | null;
  summary: string | null;
  target_phone: string | null;
  whatsapp_sent: boolean;
  resolved: boolean;
  created_at: string | null;
}

interface TrashMessage {
  id: number;
  customer_phone: string;
  role: string;
  content: string;
  created_at: string | null;
  deleted_at: string | null;
}

interface TrashOrder {
  id: number;
  customer_phone: string;
  customer_name: string | null;
  item_summary: string;
  amount_ngn: number;
  payment_status: string;
  deleted_at: string | null;
}

interface TeamMember {
  user_id: number;
  email: string;
  full_name: string;
  role: "owner" | "agent";
  created_at: string | null;
}

interface ChatMessage {
  id?: number;
  role: "user" | "assistant";
  content: string;
  created_at?: string | null;
  has_audio?: boolean;
  media_url?: string | null;
  media_mime?: string | null;
  media_name?: string | null;
  local_audio_url?: string;
  order_created?: {
    order_id: number;
    customer_name: string;
    item_summary: string;
    amount_ngn: number;
    payment_url: string | null;
  } | null;
}

interface Order {
  id: number;
  customer_phone: string;
  customer_name: string | null;
  item_summary: string;
  amount_ngn: number;
  payment_status: "pending" | "paid" | "fulfilled" | "cancelled";
  payment_method?: string;
  payment_url: string | null;
  created_at: string | null;
}

interface CatalogSource {
  filename: string;
  chunk_count: number;
  updated_at: string | null;
  preview: string;
  source_url?: string | null;
}

function formatNgn(amount: number): string {
  return `NGN ${Number(amount || 0).toLocaleString()}`;
}

function formatPaymentMethod(method?: string | null): string {
  switch (method) {
    case "paystack":
      return "Paystack";
    case "flutterwave":
      return "Flutterwave";
    case "paystack_and_transfer":
      return "Paystack / Transfer";
    case "cash_on_delivery":
      return "Pay on Delivery";
    case "bank_transfer":
      return "Bank Transfer";
    default:
      return method ? method.replace(/_/g, " ") : "Bank Transfer";
  }
}

function formatChatTime(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return "N/A";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "N/A";
  return d.toLocaleString([], {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getStatusBadge(status: Order["payment_status"]): MobileCardBadge {
  switch (status) {
    case "paid":
      return { label: "Paid", variant: "emerald" };
    case "fulfilled":
      return { label: "Fulfilled", variant: "blue" };
    case "cancelled":
      return { label: "Cancelled", variant: "red" };
    default:
      return { label: "Pending", variant: "amber" };
  }
}

function getStatusPillClass(status: Order["payment_status"]): string {
  switch (status) {
    case "paid":
      return "bg-emerald-50 text-emerald-700 dark:text-emerald-300 border-emerald-200 dark:bg-emerald-500/20 dark:text-emerald-200 dark:border-emerald-500/40";
    case "fulfilled":
      return "bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-500/20 dark:text-sky-200 dark:border-sky-500/40";
    case "cancelled":
      return "bg-red-50 text-red-700 border-red-200 dark:bg-rose-500/20 dark:text-rose-200 dark:border-rose-500/40";
    default:
      return "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/20 dark:text-amber-200 dark:border-amber-500/40";
  }
}

const INDUSTRY_OPTIONS = [
  { value: "retail", label: "Retail & Supermarkets" },
  { value: "electronics", label: "Electronics & Gadgets" },
  { value: "fashion", label: "Fashion & Apparel" },
  { value: "real_estate", label: "Real Estate & Property" },
  { value: "food_restaurant", label: "Food & Restaurants" },
  { value: "healthcare", label: "Healthcare, Pharmacy & Clinics" },
  { value: "logistics", label: "Logistics & Delivery" },
  { value: "beauty_spa", label: "Beauty, Salon & Spa" },
  { value: "education", label: "Education & Training" },
  { value: "travel_hospitality", label: "Travel & Hospitality" },
  { value: "fintech_services", label: "Financial Services / Fintech" },
  { value: "automotive", label: "Auto & Spare Parts" },
];

function formatIndustryLabel(val: string): string {
  const clean = (val || "").trim();
  const match = INDUSTRY_OPTIONS.find((opt) => opt.value.toLowerCase() === clean.toLowerCase());
  return match ? match.label : clean || "General";
}

const COUNTRY_DIAL_CODES = [
  { code: "+234", label: "NG +234" },
  { code: "+233", label: "GH +233" },
  { code: "+254", label: "KE +254" },
  { code: "+27", label: "ZA +27" },
  { code: "+44", label: "UK +44" },
  { code: "+1", label: "US +1" },
  { code: "+971", label: "AE +971" },
  { code: "+91", label: "IN +91" },
  { code: "", label: "Other (+)" },
];

function formatPhoneWithDialCode(rawInput: string, dialCode: string): string {
  const cleaned = rawInput.trim().replace(/[\s-]/g, "");
  if (!cleaned) return "";
  if (cleaned.startsWith("+")) return cleaned;
  if (dialCode) {
    return `${dialCode}${cleaned.replace(/^0+/, "")}`;
  }
  return `+${cleaned}`;
}

function splitPhoneAndDialCode(fullPhone: string): { dialCode: string; local: string } {
  const raw = (fullPhone || "").trim().replace(/[\s-]/g, "");
  if (!raw) return { dialCode: "+234", local: "" };
  const matched = COUNTRY_DIAL_CODES.filter((c) => c.code).sort((a, b) => b.code.length - a.code.length)
    .find((c) => raw.startsWith(c.code));
  if (matched) {
    return { dialCode: matched.code, local: raw.slice(matched.code.length) };
  }
  return { dialCode: "", local: raw };
}

function VoiceNotePlayer({
  businessId,
  messageId,
  localUrl,
  mediaUrl,
}: {
  businessId: number;
  messageId?: number;
  localUrl?: string;
  mediaUrl?: string | null;
}) {
  const directUrl = mediaUrl || localUrl || null;
  const [srcUrl, setSrcUrl] = useState<string | null>(directUrl);
  const [loading, setLoading] = useState(false);
  const blobUrlRef = useRef<string | null>(null);

  useEffect(() => {
    setSrcUrl(directUrl);
  }, [directUrl]);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
    };
  }, []);

  async function handleLoadAudio() {
    if (!messageId || srcUrl || loading) return;
    setLoading(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/messages/${messageId}/audio`);
      if (res.ok) {
        const blob = await res.blob();
        const nextUrl = URL.createObjectURL(blob);
        if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = nextUrl;
        setSrcUrl(nextUrl);
      }
    } finally {
      setLoading(false);
    }
  }

  if (srcUrl || directUrl) {
    return (
      <audio
        controls
        preload="metadata"
        autoPlay={!directUrl}
        src={srcUrl || directUrl || undefined}
        className="mt-1.5 h-9 min-w-[240px] sm:min-w-[280px] w-full max-w-full"
      />
    );
  }
  if (!messageId) return null;
  return (
    <button
      type="button"
      onClick={handleLoadAudio}
      disabled={loading}
      className="mt-1.5 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-600/15 hover:bg-emerald-600/25 text-emerald-800 dark:text-emerald-200 text-[11px] font-semibold cursor-pointer disabled:opacity-50"
    >
      <ButtonLoader busy={loading} busyText="Loading audio..." idleText="▶ Listen to Voice Note" />
    </button>
  );
}

function renderMessageWithLinks(text: string, onCopyUrl?: (url: string) => void) {
  const urlRegex = /(https?:\/\/[^\s<>"']+)/g;
  const parts = text.split(urlRegex);
  return parts.map((part, idx) => {
    if (!/^https?:\/\//i.test(part)) {
      return <React.Fragment key={idx}>{part}</React.Fragment>;
    }
    const match = part.match(/^(https?:\/\/[^\s<>"']*?)([.,!?;:)\]]*)$/);
    const cleanUrl = match ? match[1] : part;
    const trailing = match ? match[2] : "";
    return (
      <React.Fragment key={idx}>
        <a
          href={cleanUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="underline font-semibold text-sky-600 dark:text-sky-300 hover:text-sky-700 dark:hover:text-sky-200 break-all"
        >
          {cleanUrl}
        </a>
        {onCopyUrl && (
          <button
            type="button"
            onClick={() => onCopyUrl(cleanUrl)}
            title="Copy link"
            className="ml-1 inline-flex items-center px-1.5 py-0.5 rounded bg-gray-100 dark:bg-slate-700 hover:bg-gray-200 dark:hover:bg-slate-600 text-[10px] font-semibold text-gray-700 dark:text-slate-100 cursor-pointer align-middle"
          >
            Copy
          </button>
        )}
        {trailing}
      </React.Fragment>
    );
  });
}

function IndustryCombobox({
  value,
  query,
  onChangeValue,
  onChangeQuery,
}: {
  value: string;
  query: string;
  onChangeValue: (val: string) => void;
  onChangeQuery: (q: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const q = query.trim().toLowerCase();
  const filtered = q
    ? INDUSTRY_OPTIONS.filter(
        (opt) => opt.label.toLowerCase().includes(q) || opt.value.toLowerCase().includes(q)
      )
    : INDUSTRY_OPTIONS;
  const exactMatch = INDUSTRY_OPTIONS.some((opt) => opt.label.toLowerCase() === q);
  const isCustomSaved = Boolean(value && !INDUSTRY_OPTIONS.some((opt) => opt.value === value));

  return (
    <div className="relative">
      <div className="relative">
        <svg
          className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
          fill="none"
          stroke="currentColor"
          strokeWidth={2}
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M21 21l-4.35-4.35m0 0A7.5 7.5 0 103.5 10.5a7.5 7.5 0 0013.15 6.15z"
          />
        </svg>
        <input
          value={query}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 160)}
          onChange={(e) => {
            onChangeQuery(e.target.value);
            onChangeValue(e.target.value);
            setOpen(true);
          }}
          placeholder="Search or type custom industry..."
          className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl pl-9 pr-8 py-2 text-sm focus:bg-white dark:focus:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500 transition"
          required
        />
        {query && (
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              onChangeQuery("");
              onChangeValue("");
              setOpen(true);
            }}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-700 dark:hover:text-white text-sm font-bold cursor-pointer"
            title="Clear"
          >
            &times;
          </button>
        )}
      </div>

      {open && (
        <div className="absolute z-20 mt-1.5 w-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl shadow-lg max-h-48 overflow-y-auto py-1">
          {isCustomSaved && (!q || value.toLowerCase().includes(q)) && (
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                onChangeValue(value);
                onChangeQuery(value);
                setOpen(false);
              }}
              className="w-full text-left px-3 py-2 text-xs sm:text-sm flex items-center justify-between bg-emerald-50 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 font-semibold border-b border-gray-100 dark:border-slate-800 cursor-pointer"
            >
              <span>{value} (Custom)</span>
              <span className="text-emerald-600 font-bold">&#10003;</span>
            </button>
          )}
          {filtered.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                onChangeValue(opt.value);
                onChangeQuery(opt.label);
                setOpen(false);
              }}
              className={`w-full text-left px-3 py-2 text-xs sm:text-sm flex items-center justify-between transition cursor-pointer ${
                value === opt.value
                  ? "bg-emerald-50 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 font-semibold"
                  : "text-gray-700 dark:text-slate-100 hover:bg-gray-50 dark:hover:bg-slate-800/70"
              }`}
            >
              <span>{opt.label}</span>
              {value === opt.value && <span className="text-emerald-600 font-bold">&#10003;</span>}
            </button>
          ))}
          {q && !exactMatch && query.trim() !== value && (
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                onChangeValue(query.trim());
                setOpen(false);
              }}
              className="w-full text-left px-3 py-2 text-xs sm:text-sm bg-emerald-50/70 dark:bg-emerald-500/20 hover:bg-emerald-100 dark:hover:bg-emerald-500/30 text-emerald-800 dark:text-emerald-200 font-semibold border-t border-gray-100 dark:border-slate-800 cursor-pointer"
            >
              + Add &quot;{query.trim()}&quot; as custom industry
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function LockedOwnerPanel({
  badge,
  title,
  description,
  features,
  onTryDemo,
  onUnlock,
}: {
  badge: string;
  title: string;
  description: string;
  features: { title: string; detail: string }[];
  onTryDemo: () => void;
  onUnlock: () => void;
}) {
  return (
    <div className="max-w-4xl mx-auto">
      <div className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-xs p-6 sm:p-8 space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 border-b border-gray-200 dark:border-slate-800 pb-5">
          <div>
            <span className="inline-block text-[10px] font-extrabold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-amber-50 dark:bg-amber-500/20 text-amber-800 dark:text-amber-200 border border-amber-200 dark:border-amber-500/40">
              {badge}
            </span>
            <h2 className="text-lg sm:text-xl font-black text-gray-900 dark:text-white mt-1.5">{title}</h2>
            <p className="text-xs sm:text-sm text-gray-600 dark:text-slate-200 mt-1 leading-relaxed max-w-2xl">
              {description}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={onTryDemo}
              className="px-3.5 py-2 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white cursor-pointer"
            >
              Try Demo Inbox
            </button>
            <button
              type="button"
              onClick={onUnlock}
              className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white shadow-xs cursor-pointer"
            >
              Unlock Owner Mode
            </button>
          </div>
        </div>
        <div className="grid sm:grid-cols-2 gap-3.5">
          {features.map((feat, idx) => (
            <div key={idx} className="rounded-2xl bg-gray-50 dark:bg-slate-800/75 border border-gray-200 dark:border-slate-700 p-4 space-y-1">
              <div className="text-xs sm:text-sm font-extrabold text-gray-900 dark:text-white">{feat.title}</div>
              <p className="text-xs text-gray-600 dark:text-slate-200 leading-relaxed">{feat.detail}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export default function WhatsFlowDashboard() {
  const [darkMode, setDarkMode] = useState(false);
  const [activeTab, setActiveTab] = useState<TabId>("chat");
  const [voiceCallCount, setVoiceCallCount] = useState<number>(0);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [selectedBizId, setSelectedBizId] = useState<number>(0);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [loadingAnalytics, setLoadingAnalytics] = useState(false);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [loadingBusinesses, setLoadingBusinesses] = useState(true);
  const [showUnlockModal, setShowUnlockModal] = useState(false);
  const [showAccountModal, setShowAccountModal] = useState(false);
  const [showPlatformHelpModal, setShowPlatformHelpModal] = useState(false);
  const [escalatingApproval, setEscalatingApproval] = useState(false);
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [helpTopic, setHelpTopic] = useState("general");
  const [helpMessage, setHelpMessage] = useState("");
  const [helpAllowAccess, setHelpAllowAccess] = useState(true);
  const [sendingHelp, setSendingHelp] = useState(false);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogOptions | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);

  // Tab 1: WhatsApp Inbox & Simulator
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [chatSearch, setChatSearch] = useState("");
  const [customerPhone, setCustomerPhone] = useState("");
  const [newPhoneCountryCode, setNewPhoneCountryCode] = useState("+234");
  const [newPhoneInput, setNewPhoneInput] = useState("");
  const [mobileShowList, setMobileShowList] = useState(false);
  const [composerMode, setComposerMode] = useState<"customer_ai" | "human_reply">("customer_ai");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingConversations, setLoadingConversations] = useState(false);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [clearingChat, setClearingChat] = useState(false);
  const [loadingCatalog, setLoadingCatalog] = useState(false);
  const [renameModal, setRenameModal] = useState<{ phone: string; name: string } | null>(null);
  const [savingRename, setSavingRename] = useState(false);
  const [learnModal, setLearnModal] = useState<{ id: number; question: string; answer: string } | null>(null);
  const [savingLearn, setSavingLearn] = useState(false);
  const [showTrashModal, setShowTrashModal] = useState(false);
  const [loadingTrash, setLoadingTrash] = useState(false);
  const [trashTab, setTrashTab] = useState<"messages" | "orders">("messages");
  const [trashData, setTrashData] = useState<{ messages: TrashMessage[]; orders: TrashOrder[] }>({
    messages: [],
    orders: [],
  });
  const [restoringTrashKey, setRestoringTrashKey] = useState<string | null>(null);
  const [chatInput, setChatInput] = useState("");
  const [sendingChat, setSendingChat] = useState(false);
  const sendingChatRef = useRef(false);
  sendingChatRef.current = sendingChat;
  const pollEpochRef = useRef(0);
  const msgReqEpochRef = useRef(0);
  const voiceNoteBlobUrlsRef = useRef<string[]>([]);
  const savedDevBaselineRef = useRef({
    displayNumber: "",
    webhookUrl: "",
    liveProductsUrl: "",
    liveSalesUrl: "",
    liveSourcesJson: "[]",
  });
  const customerPhoneRef = useRef("");
  customerPhoneRef.current = customerPhone;
  const [liveSseConnected, setLiveSseConnected] = useState(false);
  const liveSseConnectedRef = useRef(false);
  liveSseConnectedRef.current = liveSseConnected;
  const [showLinkStoreModal, setShowLinkStoreModal] = useState(false);
  const [showUnlinkStoreModal, setShowUnlinkStoreModal] = useState(false);
  const [storePasskey, setStorePasskey] = useState("");
  const [loadingPasskey, setLoadingPasskey] = useState(false);
  const [generatingPasskey, setGeneratingPasskey] = useState(false);
  const [revealPasskey, setRevealPasskey] = useState(false);
  const [passkeyMeta, setPasskeyMeta] = useState<{ ttlMinutes: number; expiresAt: string | null; isExpired: boolean }>({
    ttlMinutes: 15,
    expiresAt: null,
    isExpired: false,
  });
  const [otpRemainingSec, setOtpRemainingSec] = useState<number>(0);

  useEffect(() => {
    if (!passkeyMeta.expiresAt || !storePasskey) {
      setOtpRemainingSec(0);
      return;
    }
    const targetMs = new Date(passkeyMeta.expiresAt).getTime();
    if (!Number.isFinite(targetMs)) return;
    const tick = () => {
      const diff = Math.max(0, Math.floor((targetMs - Date.now()) / 1000));
      setOtpRemainingSec(diff);
      if (diff === 0) {
        setStorePasskey("");
        setPasskeyMeta((prev) => ({ ...prev, isExpired: true }));
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [passkeyMeta.expiresAt, storePasskey]);

  async function loadStorePasskey(bizId: number) {
    if (!bizId) return;
    setLoadingPasskey(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/passkey`);
      if (res.ok) {
        const d = await res.json();
        setStorePasskey(d.passkey || "");
        setPasskeyMeta({
          ttlMinutes: Number(d.ttl_minutes || 15),
          expiresAt: d.expires_at || null,
          isExpired: Boolean(d.is_expired),
        });
      }
    } catch {
      // non-fatal
    } finally {
      setLoadingPasskey(false);
    }
  }

  async function handleGenerateStorePasskey() {
    if (!selectedBizId) return;
    setGeneratingPasskey(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/passkey/generate`, {
        method: "POST",
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      setStorePasskey(d.passkey || "");
      setPasskeyMeta({
        ttlMinutes: Number(d.ttl_minutes || 15),
        expiresAt: d.expires_at || null,
        isExpired: false,
      });
      setRevealPasskey(true);
      notify(`6-digit Store OTP generated (valid for ${d.ttl_minutes || 15} min).`, "Store OTP");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Could not generate Store OTP.");
    } finally {
      setGeneratingPasskey(false);
    }
  }
  const [chatAttachment, setChatAttachment] = useState<File | null>(null);
  const [customQuickReplies, setCustomQuickReplies] = useState<string[]>([]);
  const [editingQuickReplies, setEditingQuickReplies] = useState(false);
  const [newQuickReplyText, setNewQuickReplyText] = useState("");
  const [savingQuickReplies, setSavingQuickReplies] = useState(false);
  const [recordingVoice, setRecordingVoice] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const chatContainerRef = useRef<HTMLDivElement | null>(null);
  const chatInputRef = useRef<HTMLTextAreaElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const recordTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const cancelVoiceRef = useRef(false);
  const forceScrollRef = useRef(true);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [expandedTranscripts, setExpandedTranscripts] = useState<Record<string, boolean>>({});

  // Tab 2: Orders (Search, Filter, Pagination, Detail Modal)
  const [orders, setOrders] = useState<Order[]>([]);
  const [escalations, setEscalations] = useState<EscalationItem[]>([]);
  const [showAllEscalations, setShowAllEscalations] = useState(false);
  const [loadingOrders, setLoadingOrders] = useState(false);
  const [orderSearch, setOrderSearch] = useState("");
  const [orderStatusFilter, setOrderStatusFilter] = useState<string>("all");
  const [orderPage, setOrderPage] = useState(1);
  const [orderPageSize, setOrderPageSize] = useState(10);
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);

  // Tab 3: Catalog Manager
  const [catalogSources, setCatalogSources] = useState<CatalogSource[]>([]);

  // Tab 4: Per-Business AI Personality, Payments & Escalation Settings
  const [settingsTone, setSettingsTone] = useState<AiTone>("friendly_lagos");
  const [settingsEscalationEntries, setSettingsEscalationEntries] = useState<
    Array<{ dialCode: string; local: string }>
  >([{ dialCode: "+234", local: "" }]);
  const [settingsWelcome, setSettingsWelcome] = useState("");
  const [settingsPhoneId, setSettingsPhoneId] = useState("");
  const [settingsWhatsappDisplayNumber, setSettingsWhatsappDisplayNumber] = useState("");
  const [settingsPaymentMode, setSettingsPaymentMode] = useState<PaymentMode>("bank_transfer");
  const [settingsBankDetails, setSettingsBankDetails] = useState("");
  const [bankInputUnlocked, setBankInputUnlocked] = useState(false);
  const [settingsOwnerName, setSettingsOwnerName] = useState("");
  const [settingsBusinessSummary, setSettingsBusinessSummary] = useState("");
  const [settingsBizName, setSettingsBizName] = useState("");
  const [settingsStoreCode, setSettingsStoreCode] = useState("");
  const [settingsBizIndustry, setSettingsBizIndustry] = useState("retail");
  const [settingsIndustryQuery, setSettingsIndustryQuery] = useState("Retail & Supermarkets");
  const [syncingBusiness, setSyncingBusiness] = useState(false);
  const [settingsEscalationStages, setSettingsEscalationStages] = useState<string[]>([
    "serious_buyer",
    "urgent_or_complaint",
    "human_requested",
  ]);
  const [settingsAutoRemindHours, setSettingsAutoRemindHours] = useState<number>(0);
  const [settingsLiveProductsUrl, setSettingsLiveProductsUrl] = useState("");
  const [settingsLiveSalesUrl, setSettingsLiveSalesUrl] = useState("");
  const [settingsLiveSources, setSettingsLiveSources] = useState<LiveApiSource[]>([]);
  const [settingsLiveApiKey, setSettingsLiveApiKey] = useState("");
  const [settingsLiveAuthType, setSettingsLiveAuthType] = useState<"x_api_key" | "bearer" | "custom_header" | "none">("x_api_key");
  const [settingsLiveAuthHeader, setSettingsLiveAuthHeader] = useState("");
  const [settingsWebhookUrl, setSettingsWebhookUrl] = useState("");
  const [settingsWebhookSecret, setSettingsWebhookSecret] = useState("");
  const [testingWebhook, setTestingWebhook] = useState(false);
  const [togglingWidget, setTogglingWidget] = useState(false);
  const [showApiGuide, setShowApiGuide] = useState(false);
  const [testingLiveApi, setTestingLiveApi] = useState(false);
  const [savingLiveApi, setSavingLiveApi] = useState(false);
  const [showBulkLive, setShowBulkLive] = useState(false);
  const [bulkLiveText, setBulkLiveText] = useState("");
  const [staffList, setStaffList] = useState<StaffMember[]>([]);
  const [loadingStaff, setLoadingStaff] = useState(false);
  const [staffSearch, setStaffSearch] = useState("");
  const [staffRoleFilter, setStaffRoleFilter] = useState("all");
  const [staffPage, setStaffPage] = useState(1);
  const [staffPageSize, setStaffPageSize] = useState(10);
  const [staffTabUnlocked, setStaffTabUnlocked] = useState(false);
  const [staffPanelMode, setStaffPanelMode] = useState<"list" | "add" | "roles" | "pins">("list");
  const [editingStaffId, setEditingStaffId] = useState<number | null>(null);
  const [staffNameInput, setStaffNameInput] = useState("");
  const [staffCountryCode, setStaffCountryCode] = useState("+234");
  const [staffPhoneInput, setStaffPhoneInput] = useState("");
  const [staffRoleInput, setStaffRoleInput] = useState("cashier");
  const [staffBranchInput, setStaffBranchInput] = useState("");
  const [editStaffFacilityAnchor, setEditStaffFacilityAnchor] = useState<string | null>(null);
  const [savingStaff, setSavingStaff] = useState(false);
  const [liveFacilities, setLiveFacilities] = useState<LiveFacility[]>([]);
  const [syncingLiveStaff, setSyncingLiveStaff] = useState(false);
  const [showStaffSyncBar, setShowStaffSyncBar] = useState(false);
  const [staffBranchesUrlInput, setStaffBranchesUrlInput] = useState("");
  const [staffApiUrlInput, setStaffApiUrlInput] = useState("");
  const [staffSyncCountryCode, setStaffSyncCountryCode] = useState("");
  const [rolePermissions, setRolePermissions] = useState<Record<string, string[]>>({
    owner: ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    developer: ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    manager: ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries"],
    inventory_manager: ["view_stock_counts", "view_deliveries"],
    cashier: ["view_stock_counts", "view_deliveries"],
    customer: ["table:products", "table:branches", "table:services", "table:catalog"],
  });
  const [roleOrder, setRoleOrder] = useState<string[]>(["owner", "developer", "manager", "inventory_manager", "cashier", "customer"]);
  const [roleTones, setRoleTones] = useState<Record<string, AiTone>>({
    owner: "friendly_lagos",
    developer: "developer_technical",
    manager: "friendly_lagos",
    inventory_manager: "friendly_lagos",
    cashier: "friendly_lagos",
    customer: "friendly_lagos",
  });
  const [liveTableSchemas, setLiveTableSchemas] = useState<
    Array<{ name: string; description: string; ok: boolean; fields: string[] }>
  >([]);
  const [loadingLiveSchemas, setLoadingLiveSchemas] = useState(false);
  const [draggedRoleKey, setDraggedRoleKey] = useState<string | null>(null);
  const [savingRolePerm, setSavingRolePerm] = useState<string | null>(null);
  const [selectedRoleKey, setSelectedRoleKey] = useState<string>("owner");
  const [newCustomRoleName, setNewCustomRoleName] = useState<string>("");
  const [creatingCustomRole, setCreatingCustomRole] = useState<boolean>(false);
  const [customPermissions, setCustomPermissions] = useState<
    Array<{ id?: number; perm_key: string; label: string; description: string }>
  >([]);
  const [newCustomPermLabel, setNewCustomPermLabel] = useState<string>("");
  const [newCustomPermDesc, setNewCustomPermDesc] = useState<string>("");
  const [creatingCustomPerm, setCreatingCustomPerm] = useState<boolean>(false);
  const [pinTypeEdit, setPinTypeEdit] = useState<"staff" | "developer">("staff");
  const [currentPinInput, setCurrentPinInput] = useState("");
  const [newPinInput, setNewPinInput] = useState("");
  const [savingPin, setSavingPin] = useState(false);
  const [pinPrompt, setPinPrompt] = useState<{
    pinType: "staff" | "developer";
    title: string;
    subtitle: string;
    onVerified: (pin: string) => Promise<void> | void;
  } | null>(null);
  const [pinPromptValue, setPinPromptValue] = useState("");
  const [pinPromptBusy, setPinPromptBusy] = useState(false);
  const [pinPromptError, setPinPromptError] = useState("");
  const [teamMembers, setTeamMembers] = useState<TeamMember[]>([]);
  const [newMemberEmail, setNewMemberEmail] = useState("");
  const [newMemberRole, setNewMemberRole] = useState<"agent" | "owner">("agent");
  const [newMemberPassword, setNewMemberPassword] = useState("");
  const [savingMember, setSavingMember] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);
  const [savingSectionKey, setSavingSectionKey] = useState<string | null>(null);
  const [catalogFilename, setCatalogFilename] = useState("");
  const [catalogText, setCatalogText] = useState("");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [catalogUrl, setCatalogUrl] = useState("");
  const [catalogUrlFollow, setCatalogUrlFollow] = useState(true);
  const [savingCatalog, setSavingCatalog] = useState(false);

  const pushToast = useCallback((variant: AlertVariant, title: string, message?: string) => {
    emitToastAlert({ variant, title, message });
  }, []);

  const notify = useCallback(
    (msg: string, title = "Done") => {
      pushToast("success", title, msg);
    },
    [pushToast]
  );

  const notifyError = useCallback(
    (msg: string, title = "Action Failed") => {
      emitPopupAlert({ variant: "error", title, message: msg });
    },
    []
  );

  const confirmAction = useCallback((opts: ConfirmDialogOptions) => {
    setConfirmDialog(opts);
  }, []);

  async function runConfirm() {
    if (!confirmDialog) return;
    setConfirmBusy(true);
    try {
      await confirmDialog.onConfirm();
      setConfirmDialog(null);
    } finally {
      setConfirmBusy(false);
    }
  }

  const isDemoSandbox = authChecked && authStatus ? !authStatus.authenticated && authStatus.app_mode === "demo" : false;

  useEffect(() => {
    if (!selectedBizId || isDemoSandbox) {
      setCustomQuickReplies([]);
      return;
    }
    let cancelled = false;
    apiFetch(`/api/v1/businesses/${selectedBizId}/quick-replies`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data && Array.isArray(data.quick_replies)) {
          setCustomQuickReplies(data.quick_replies);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedBizId, isDemoSandbox]);

  const hasValidSelectedBiz = useMemo(
    () => selectedBizId > 0 && businesses.some((b) => b.id === selectedBizId),
    [selectedBizId, businesses]
  );

  async function loadBusinesses() {
    let hadWarmBoot = false;
    const urlBizId =
      typeof window !== "undefined"
        ? Number(new URLSearchParams(window.location.search).get("biz") || 0)
        : 0;
    const tok = getOwnerToken();
    if (typeof window !== "undefined" && tok) {
      try {
        const cachedRaw = window.sessionStorage.getItem("whatsflow_boot_v1");
        if (cachedRaw) {
          const parsed = JSON.parse(cachedRaw) as {
            authStatus?: AuthStatus;
            businesses?: Business[];
            ts?: number;
          };
          if (
            parsed?.authStatus?.authenticated &&
            Array.isArray(parsed?.businesses) &&
            Date.now() - Number(parsed.ts || 0) < 180_000
          ) {
            hadWarmBoot = true;
            setAuthStatus(parsed.authStatus);
            setBusinesses(parsed.businesses);
            setAuthChecked(true);
            const warmTargetId =
              urlBizId && parsed.businesses.some((b) => b.id === urlBizId)
                ? urlBizId
                : !parsed.businesses.some((b) => b.id === selectedBizId)
                ? (parsed.businesses[0]?.id || 0)
                : selectedBizId;
            if (warmTargetId && warmTargetId !== selectedBizId) {
              setSelectedBizId(warmTargetId);
            }
          }
        }
      } catch {
        // ignore malformed cache
      }
    }
    if (!hadWarmBoot) setLoadingBusinesses(true);
    try {
      const bizListUrl =
        urlBizId > 0
          ? `/api/v1/businesses?include_biz_id=${encodeURIComponent(String(urlBizId))}`
          : "/api/v1/businesses";
      const [authRes, bizRes] = await Promise.all([
        apiFetch("/api/v1/auth/status"),
        tok ? apiFetch(bizListUrl) : Promise.resolve(null),
      ]);
      if (!authRes.ok) throw new Error(`HTTP ${authRes.status}`);
      const statusData: AuthStatus = await authRes.json();

      if (!statusData.authenticated) {
        setAuthStatus(statusData);
        setSelectedBizId(0);
        setBusinesses([]);
        setOrders([]);
        setCatalogSources([]);
        setConversations([]);
        setAnalytics(null);
        return;
      }

      const res = bizRes ?? (await apiFetch(bizListUrl));
      if (res.status === 401) {
        clearOwnerToken();
        setAuthStatus({ ...statusData, authenticated: false });
        setSelectedBizId(0);
        setBusinesses([]);
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: Business[] = await res.json();
      setAuthStatus(statusData);
      setBusinesses(data);
      if (typeof window !== "undefined") {
        try {
          window.sessionStorage.setItem(
            "whatsflow_boot_v1",
            JSON.stringify({ authStatus: statusData, businesses: data, ts: Date.now() })
          );
        } catch {
          // ignore quota error
        }
      }
      if (data.length === 0) {
        setSelectedBizId(0);
        setOrders([]);
        setCatalogSources([]);
        setConversations([]);
        setAnalytics(null);
        return;
      }
      const targetBizId =
        urlBizId && data.some((b) => b.id === urlBizId)
          ? urlBizId
          : !data.some((b) => b.id === selectedBizId)
          ? data[0].id
          : selectedBizId;
      if (targetBizId !== selectedBizId) {
        setLoadingAnalytics(true);
        setLoadingConversations(true);
        setLoadingOrders(true);
        setLoadingCatalog(true);
        setLoadingStaff(true);
        setSelectedBizId(targetBizId);
      }
    } catch {
      if (!hadWarmBoot) {
        notifyError(
          "Could not connect to WhatsFlow API. Make sure FastAPI is running.",
          "Backend Offline"
        );
      }
    } finally {
      setLoadingBusinesses(false);
      setAuthChecked(true);
    }
  }

  async function loadAnalytics(bizId: number, silent = false) {
    if (!silent) setLoadingAnalytics(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/analytics`);
      if (res.ok) setAnalytics(await res.json());
    } catch {
      // handled silently
    } finally {
      if (!silent) setLoadingAnalytics(false);
    }
  }

  async function loadConversations(bizId: number, silent = false) {
    if (!silent) setLoadingConversations(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/conversations`);
      if (!res.ok) return;
      const data: ConversationSummary[] = await res.json();
      setConversations(data);
    } catch {
      // handled silently
    } finally {
      if (!silent) setLoadingConversations(false);
    }
  }

  async function loadMessages(bizId: number, phone: string) {
    const cleanPhone = phone.trim();
    if (!cleanPhone) return;
    const reqEpoch = ++msgReqEpochRef.current;
    forceScrollRef.current = true;
    setMessages([]);
    setLoadingMessages(true);
    try {
      const res = await apiFetch(
        `/api/v1/businesses/${bizId}/messages?customer_phone=${encodeURIComponent(cleanPhone)}`
      );
      if (res.ok) {
        const rows = await res.json();
        if (reqEpoch !== msgReqEpochRef.current || customerPhoneRef.current.trim() !== cleanPhone) return;
        forceScrollRef.current = true;
        setMessages(rows);
      }
    } catch {
      // handled silently
    } finally {
      if (reqEpoch === msgReqEpochRef.current) {
        setLoadingMessages(false);
      }
    }
  }

  async function loadOrders(bizId: number) {
    setLoadingOrders(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/orders`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setOrders(await res.json());
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to load orders");
    } finally {
      setLoadingOrders(false);
    }
  }

  async function loadCatalogSources(bizId: number) {
    setLoadingCatalog(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/catalog`);
      if (res.ok) setCatalogSources(await res.json());
    } catch {
      // handled silently
    } finally {
      setLoadingCatalog(false);
    }
  }

  async function loadEscalations(bizId: number) {
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/escalations`);
      if (res.ok) setEscalations(await res.json());
    } catch {
      // handled silently
    }
  }

  async function loadTrash(bizId: number) {
    if (!bizId) return;
    setLoadingTrash(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/trash`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setTrashData({
        messages: Array.isArray(data?.messages) ? data.messages : [],
        orders: Array.isArray(data?.orders) ? data.orders : [],
      });
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to load trash.");
    } finally {
      setLoadingTrash(false);
    }
  }

  async function handleRestoreMessage(messageId: number) {
    setRestoringTrashKey(`msg-${messageId}`);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/messages/${messageId}/restore`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setTrashData((prev) => ({
        ...prev,
        messages: prev.messages.filter((m) => m.id !== messageId),
      }));
      void loadConversations(selectedBizId);
      if (customerPhone) void loadMessages(selectedBizId, customerPhone);
      void loadAnalytics(selectedBizId);
      notify("Message restored to inbox.", "Restored");
    } catch {
      notifyError("Failed to restore message.");
    } finally {
      setRestoringTrashKey(null);
    }
  }

  async function handleRestoreOrder(orderId: number) {
    setRestoringTrashKey(`ord-${orderId}`);
    try {
      const res = await apiFetch(`/api/v1/orders/${orderId}/restore`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setTrashData((prev) => ({
        ...prev,
        orders: prev.orders.filter((o) => o.id !== orderId),
      }));
      void loadOrders(selectedBizId);
      void loadAnalytics(selectedBizId);
      notify(`Order #${orderId} restored.`, "Order Restored");
    } catch {
      notifyError("Failed to restore order.");
    } finally {
      setRestoringTrashKey(null);
    }
  }

  async function handleResolveEscalation(escalationId: number) {
    setEscalations((prev) => prev.filter((e) => e.id !== escalationId));
    try {
      const res = await apiFetch(`/api/v1/escalations/${escalationId}/resolve`, {
        method: "PATCH",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      notify("Marked follow-up as handled.", "Follow-Up Resolved");
    } catch {
      void loadEscalations(selectedBizId);
      notifyError("Failed to update follow-up status.");
    }
  }

  async function handleSaveEscalationAnswer(e: React.FormEvent) {
    e.preventDefault();
    if (!learnModal || !learnModal.answer.trim()) return;
    setSavingLearn(true);
    try {
      const res = await apiFetch(`/api/v1/escalations/${learnModal.id}/learn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: learnModal.question.trim() || undefined,
          answer: learnModal.answer.trim(),
          resolve: true,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }
      setEscalations((prev) => prev.filter((item) => item.id !== learnModal.id));
      setLearnModal(null);
      void loadCatalogSources(selectedBizId);
      void loadAnalytics(selectedBizId);
      notify("Answer added to AI Catalog & follow-up marked resolved.", "AI Learned FAQ");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to save answer to catalog.");
    } finally {
      setSavingLearn(false);
    }
  }

  async function loadTeamMembers(bizId: number) {
    if (!bizId) return;
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/members`);
      if (res.ok) setTeamMembers(await res.json());
    } catch {
      // handled silently
    }
  }

  async function handleAddTeamMember() {
    if (!newMemberEmail.trim() || !selectedBizId) return;
    setSavingMember(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/members`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: newMemberEmail.trim(),
          role: newMemberRole,
          password: newMemberPassword.trim() || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setNewMemberEmail("");
      setNewMemberPassword("");
      void loadTeamMembers(selectedBizId);
      notify(`Added ${data.email} as ${data.role}.`, "Team Updated");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to add team member.");
    } finally {
      setSavingMember(false);
    }
  }

  function parseBulkLiveSourcesText(rawText: string): LiveApiSource[] {
    const raw = rawText.trim();
    if (!raw) return [];
    let parsed: LiveApiSource[] = [];
    if (raw.startsWith("[") || raw.startsWith("{")) {
      try {
        const jsonVal = JSON.parse(raw);
        const arr = Array.isArray(jsonVal)
          ? jsonVal
          : Array.isArray(jsonVal?.endpoints)
            ? jsonVal.endpoints
            : Array.isArray(jsonVal?.tables)
              ? jsonVal.tables
              : Array.isArray(jsonVal?.data)
                ? jsonVal.data
                : null;
        if (arr) {
          parsed = arr
            .filter((x: unknown): x is { name: string; url: string; description?: string } =>
              Boolean(
                x &&
                  typeof x === "object" &&
                  typeof (x as { name?: unknown }).name === "string" &&
                  typeof (x as { url?: unknown }).url === "string"
              )
            )
            .map((x: { name: string; url: string; description?: string }) => ({
              name: x.name.trim(),
              url: x.url.trim(),
              description: typeof x.description === "string" ? x.description.trim() : "",
            }));
        }
      } catch {
        // fall through to line/CSV parser
      }
    }
    if (parsed.length === 0) {
      for (const rawLine of raw.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line) continue;
        const arrowMatch = line.match(/^([a-zA-Z0-9_-]+)\s*->\s*(https?:\/\/\S+)(?:\s*\((?:Description:\s*)?([^)]+)\))?/i);
        if (arrowMatch) {
          parsed.push({
            name: arrowMatch[1].trim(),
            url: arrowMatch[2].trim(),
            description: (arrowMatch[3] || "").trim(),
          });
          continue;
        }
        const sepParts = line.split(/\s*\|\s*/);
        if (sepParts.length >= 2 && /^https?:\/\//i.test(sepParts[1])) {
          parsed.push({
            name: sepParts[0].trim(),
            url: sepParts[1].trim(),
            description: (sepParts[2] || "").trim(),
          });
          continue;
        }
        // CSV line: name,url,description (with optional quotes)
        const csvCells: string[] = [];
        let curCell = "";
        let inQuotes = false;
        for (let i = 0; i < line.length; i++) {
          const ch = line[i];
          if (ch === '"') {
            inQuotes = !inQuotes;
          } else if (ch === "," && !inQuotes) {
            csvCells.push(curCell.trim());
            curCell = "";
          } else {
            curCell += ch;
          }
        }
        csvCells.push(curCell.trim());
        if (csvCells.length >= 2 && /^https?:\/\//i.test(csvCells[1])) {
          parsed.push({
            name: csvCells[0],
            url: csvCells[1],
            description: csvCells[2] || "",
          });
        }
      }
    }
    return parsed.filter((x) => x.name && /^https?:\/\//i.test(x.url));
  }

  function mergeBulkLiveSources(parsed: LiveApiSource[]) {
    if (parsed.length === 0) {
      notifyError("Could not parse endpoints. Paste CSV, JSON, or 'name -> https://...' lines.");
      return;
    }
    setSettingsLiveSources((prev) => {
      const next = [...prev.filter((p) => p.name.trim() && p.url.trim())];
      for (const item of parsed) {
        const idx = next.findIndex((x) => x.name.toLowerCase() === item.name.toLowerCase());
        if (idx >= 0) next[idx] = item;
        else next.push(item);
      }
      return next;
    });
    setBulkLiveText("");
    setShowBulkLive(false);
    notify(`Added ${parsed.length} table endpoint(s). Click "Save Live Tables" to persist.`, "Bulk Import");
  }

  function handleBulkParseLiveSources() {
    mergeBulkLiveSources(parseBulkLiveSourcesText(bulkLiveText));
  }

  async function handleBulkLiveFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      mergeBulkLiveSources(parseBulkLiveSourcesText(text));
    } catch {
      notifyError("Could not read selected file.");
    }
  }

  const staffReqEpochRef = useRef(0);

  async function loadLiveTableSchemas(bizId: number) {
    if (!bizId) return;
    setLoadingLiveSchemas(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${bizId}/live-api/schema`);
      if (res.ok) {
        const data = await res.json();
        setLiveTableSchemas(Array.isArray(data?.tables) ? data.tables : []);
      }
    } catch {
      // ignore schema discovery network errors silently
    } finally {
      setLoadingLiveSchemas(false);
    }
  }

  async function loadStaffAndRoles(bizId: number) {
    if (!bizId) return;
    const myEpoch = ++staffReqEpochRef.current;
    setLoadingStaff(true);
    void loadLiveTableSchemas(bizId);
    try {
      const [staffRes, rolesRes, customPermRes] = await Promise.all([
        apiFetch(`/api/v1/businesses/${bizId}/staff`),
        apiFetch(`/api/v1/businesses/${bizId}/staff/roles`),
        apiFetch(`/api/v1/businesses/${bizId}/staff/permissions`),
      ]);
      if (myEpoch !== staffReqEpochRef.current) return;
      if (staffRes.ok) setStaffList(await staffRes.json());
      if (customPermRes.ok) setCustomPermissions(await customPermRes.json());
      if (rolesRes.ok) {
        const rolesData: Record<string, { permissions?: string[]; ai_tone?: AiTone } | string[]> = await rolesRes.json();
        const permsMap: Record<string, string[]> = {};
        const tonesMap: Record<string, AiTone> = {};
        for (const [k, v] of Object.entries(rolesData)) {
          if (Array.isArray(v)) {
            permsMap[k] = v;
            tonesMap[k] = k === "developer" ? "developer_technical" : "friendly_lagos";
          } else {
            permsMap[k] = Array.isArray(v?.permissions) ? v.permissions : [];
            tonesMap[k] =
              (v?.ai_tone as AiTone) ||
              (k === "developer" ? "developer_technical" : "friendly_lagos");
          }
        }
        setRolePermissions(permsMap);
        setRoleTones(tonesMap);
        const hierarchy = ["owner", "developer", "manager", "inventory_manager", "cashier"];
        const keys = Object.keys(permsMap);
        const ordered = [
          ...hierarchy.filter((k) => keys.includes(k)),
          ...keys.filter((k) => !hierarchy.includes(k) && k !== "customer"),
          ...(keys.includes("customer") ? ["customer"] : []),
        ];
        setRoleOrder(ordered);
      }
    } catch {
      // handled silently
    } finally {
      if (myEpoch === staffReqEpochRef.current) {
        setLoadingStaff(false);
      }
    }
  }

  async function handleSaveStaff(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedBizId || !staffNameInput.trim() || !staffPhoneInput.trim()) return;
    const formattedPhone = formatPhoneWithDialCode(staffPhoneInput, staffCountryCode);
    setSavingStaff(true);
    try {
      const isEdit = editingStaffId !== null;
      const url = isEdit
        ? `/api/v1/businesses/${selectedBizId}/staff/${editingStaffId}`
        : `/api/v1/businesses/${selectedBizId}/staff`;
      const res = await apiFetch(url, {
        method: isEdit ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: staffNameInput.trim(),
          phone: formattedPhone,
          role: staffRoleInput,
          branch_name: staffBranchInput.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setStaffNameInput("");
      setStaffPhoneInput("");
      setStaffBranchInput("");
      setEditingStaffId(null);
      setEditStaffFacilityAnchor(null);
      setStaffPanelMode("list");
      await loadStaffAndRoles(selectedBizId);
      notify(isEdit ? "Staff member updated." : "Staff member added.", "Staff Saved");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to save staff member");
    } finally {
      setSavingStaff(false);
    }
  }

  function openEditStaffForm(s: StaffMember, facilityAnchor: string | null = null) {
    const split = splitPhoneAndDialCode(s.phone);
    setEditingStaffId(s.id);
    setStaffNameInput(s.full_name);
    setStaffCountryCode(s.phone ? split.dialCode : (staffSyncCountryCode || "+234"));
    setStaffPhoneInput(split.local);
    setStaffRoleInput(s.role);
    setStaffBranchInput(s.branch_name || "");
    setEditStaffFacilityAnchor(facilityAnchor);
    setStaffPanelMode("list");
  }

  function closeStaffEditor() {
    setEditingStaffId(null);
    setEditStaffFacilityAnchor(null);
    setStaffPanelMode("list");
  }

  function renderStaffEditorForm(titleLabel: string, inlineCard = false) {
    return (
      <form
        onSubmit={handleSaveStaff}
        className={
          inlineCard
            ? "space-y-3"
            : "rounded-2xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50/50 dark:bg-emerald-950/25 p-4 space-y-3"
        }
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className={inlineCard ? "text-xs font-extrabold uppercase tracking-wide text-emerald-700 dark:text-emerald-300" : "text-sm font-bold text-gray-900 dark:text-white"}>
            {titleLabel}
          </h3>
          {inlineCard && (
            <button
              type="button"
              onClick={closeStaffEditor}
              className="text-xs font-bold text-gray-500 hover:text-gray-800 dark:text-slate-300 cursor-pointer"
            >
              Close
            </button>
          )}
        </div>
        <div className="grid sm:grid-cols-12 gap-3">
          <div className="sm:col-span-3">
            <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
              Full Name (AI greets by First Name)
            </label>
            <input
              type="text"
              required
              value={staffNameInput}
              onChange={(e) => setStaffNameInput(e.target.value)}
              placeholder="e.g. Tunde Balogun"
              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
          <div className="sm:col-span-4">
            <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
              WhatsApp Phone Number
            </label>
            <div className="flex gap-1.5">
              <select
                value={staffCountryCode}
                onChange={(e) => setStaffCountryCode(e.target.value)}
                className="bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2 py-2 text-xs font-semibold"
              >
                {COUNTRY_DIAL_CODES.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.label}
                  </option>
                ))}
              </select>
              <input
                type="tel"
                required
                value={staffPhoneInput}
                onChange={(e) => setStaffPhoneInput(e.target.value)}
                placeholder="800 000 0000"
                className="flex-1 min-w-0 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
          </div>
          <div className="sm:col-span-3">
            <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
              Facility / Branch (Optional)
            </label>
            <input
              type="text"
              value={staffBranchInput}
              onChange={(e) => setStaffBranchInput(e.target.value)}
              placeholder="e.g. Main Warehouse"
              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>
          <div className="sm:col-span-2">
            <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
              Staff Role
            </label>
            <select
              value={staffRoleInput}
              onChange={(e) => setStaffRoleInput(e.target.value)}
              className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm font-semibold capitalize"
            >
              {roleOrder
                .filter((k) => k in rolePermissions)
                .concat(Object.keys(rolePermissions).filter((k) => !roleOrder.includes(k)))
                .map((rKey) => (
                  <option key={rKey} value={rKey}>
                    {rKey.replace(/_/g, " ")}
                  </option>
                ))}
            </select>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="submit"
            disabled={savingStaff}
            className="px-4 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-60 cursor-pointer"
          >
            <ButtonLoader
              busy={savingStaff}
              busyText={editingStaffId !== null ? "Updating Staff..." : "Saving Staff..."}
              idleText={editingStaffId !== null ? "Update Staff" : "Save Staff Member"}
            />
          </button>
          <button
            type="button"
            onClick={closeStaffEditor}
            className="px-3.5 py-2 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 cursor-pointer"
          >
            Cancel
          </button>
        </div>
      </form>
    );
  }

  async function handleSyncLiveFacilitiesAndStaff(saveUrls = false) {
    if (!selectedBizId) return;
    setSyncingLiveStaff(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/staff/sync-live`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          branches_url: staffBranchesUrlInput.trim() || null,
          staff_url: staffApiUrlInput.trim() || null,
          save_urls: saveUrls,
          default_country_code: staffSyncCountryCode || null,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const nextFacilities: LiveFacility[] = Array.isArray(data.facilities) ? data.facilities : [];
      setLiveFacilities(nextFacilities);
      if (data.branches_url && !staffBranchesUrlInput.trim()) setStaffBranchesUrlInput(data.branches_url);
      if (data.staff_url && !staffApiUrlInput.trim()) setStaffApiUrlInput(data.staff_url);
      await loadStaffAndRoles(selectedBizId);
      if (saveUrls) await loadBusinesses();

      const facCount = nextFacilities.length;
      const stCount = Number(data.synced_staff_count || 0);
      const newRoles: string[] = Array.isArray(data.created_roles) ? data.created_roles : [];
      if (facCount === 0 && stCount === 0 && (data.facilities_error || data.staff_error || (!data.branches_url && !data.staff_url))) {
        const msg =
          data.staff_error ||
          data.facilities_error ||
          "No Branches/Facilities or Staff API URL configured yet. Enter your Live Database API URLs below and click Save URLs & Sync.";
        setShowStaffSyncBar(true);
        notifyError(msg);
      } else {
        const roleNote =
          newRoles.length > 0
            ? ` Added role(s): ${newRoles.map((r) => r.replace(/_/g, " ")).join(", ")}.`
            : "";
        notify(
          `Synced ${facCount} facility/warehouse(s) and ${stCount} staff member(s).${roleNote}`,
          "Facilities & Staff Synced"
        );
      }
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to sync facilities & staff from Live API");
    } finally {
      setSyncingLiveStaff(false);
    }
  }

  function handleDeleteStaff(staff: StaffMember) {
    confirmAction({
      title: `Remove ${staff.full_name}?`,
      message: `Remove ${staff.full_name} (${staff.phone}) from registered staff? The AI will treat them as a regular customer.`,
      confirmLabel: "Remove Staff",
      cancelLabel: "Cancel",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/staff/${staff.id}`, {
            method: "DELETE",
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setStaffList((prev) => prev.filter((s) => s.id !== staff.id));
          notify(`Removed ${staff.full_name}.`, "Staff Removed");
        } catch {
          notifyError("Failed to remove staff member.");
        }
      },
    });
  }

  async function handleSaveRolePermissions(roleKey: string, nextPerms: string[], nextTone?: AiTone) {
    if (!selectedBizId) return;
    const toneToSave = nextTone || roleTones[roleKey] || "friendly_lagos";
    setRolePermissions((prev) => ({ ...prev, [roleKey]: nextPerms }));
    setRoleTones((prev) => ({ ...prev, [roleKey]: toneToSave }));
    setSavingRolePerm(roleKey);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/staff/roles`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: roleKey, permissions: nextPerms, ai_tone: toneToSave }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      notify(`Saved permissions & AI tone for ${roleKey.replace(/_/g, " ")}.`, "Role Saved");
    } catch {
      notifyError("Failed to save role permissions.");
      void loadStaffAndRoles(selectedBizId);
    } finally {
      setSavingRolePerm(null);
    }
  }

  async function handleCreateCustomRole(e: React.FormEvent) {
    e.preventDefault();
    const slug = newCustomRoleName
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
    if (!slug || !selectedBizId) return;
    setCreatingCustomRole(true);
    try {
      await handleSaveRolePermissions(slug, ["view_stock_counts"]);
      setRoleOrder((prev) => (prev.includes(slug) ? prev : [...prev, slug]));
      setSelectedRoleKey(slug);
      setNewCustomRoleName("");
    } finally {
      setCreatingCustomRole(false);
    }
  }

  function handleDeleteCustomRole(roleKey: string) {
    if (!selectedBizId) return;
    confirmAction({
      title: `Delete Role "${roleKey.replace(/_/g, " ")}"?`,
      message: "Remove this custom staff role permanently? Existing staff assigned to it will fall back to default permissions.",
      confirmLabel: "Yes, Delete Role",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(
            `/api/v1/businesses/${selectedBizId}/staff/roles/${encodeURIComponent(roleKey)}`,
            { method: "DELETE" }
          );
          if (!res.ok) {
            const d = await res.json().catch(() => ({}));
            throw new Error(d.detail || `HTTP ${res.status}`);
          }
          setRolePermissions((prev) => {
            const next = { ...prev };
            delete next[roleKey];
            return next;
          });
          setRoleOrder((prev) => prev.filter((k) => k !== roleKey));
          if (selectedRoleKey === roleKey) setSelectedRoleKey("owner");
          notify(`Deleted custom role "${roleKey.replace(/_/g, " ")}".`, "Role Removed");
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Failed to delete custom role");
        }
      },
    });
  }

  async function handleCreateCustomPermission(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedBizId || newCustomPermLabel.trim().length < 2) return;
    setCreatingCustomPerm(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/staff/permissions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          label: newCustomPermLabel.trim(),
          description: newCustomPermDesc.trim(),
        }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || `HTTP ${res.status}`);
      }
      const created = await res.json();
      setCustomPermissions((prev) => [...prev, created]);
      setNewCustomPermLabel("");
      setNewCustomPermDesc("");
      notify(`Added permission "${created.label}". Toggle it on any role and click "Save Role Toggles".`, "Permission Added");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to create custom permission");
    } finally {
      setCreatingCustomPerm(false);
    }
  }

  function handleDeleteCustomPermission(permKey: string, label: string) {
    if (!selectedBizId) return;
    confirmAction({
      title: `Remove Permission "${label}"?`,
      message: "Remove this custom permission toggle from all roles in this workspace?",
      confirmLabel: "Yes, Remove Permission",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(
            `/api/v1/businesses/${selectedBizId}/staff/permissions/${encodeURIComponent(permKey)}`,
            { method: "DELETE" }
          );
          if (!res.ok) {
            const d = await res.json().catch(() => ({}));
            throw new Error(d.detail || `HTTP ${res.status}`);
          }
          setCustomPermissions((prev) => prev.filter((p) => p.perm_key !== permKey));
          setRolePermissions((prev) => {
            const next: Record<string, string[]> = {};
            for (const [role, list] of Object.entries(prev)) {
              next[role] = list.filter((k) => k !== permKey);
            }
            return next;
          });
          notify(`Removed custom permission "${label}".`, "Permission Removed");
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Failed to delete custom permission");
        }
      },
    });
  }

  async function handleUpdateSecurityPin(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedBizId) return;
    setSavingPin(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/pins`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pin_type: pinTypeEdit,
          current_pin: currentPinInput.trim() || null,
          new_pin: newPinInput.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setBusinesses((prev) =>
        prev.map((b) =>
          b.id === selectedBizId
            ? {
                ...b,
                has_staff_pin: pinTypeEdit === "staff" ? data.has_pin : b.has_staff_pin,
                has_developer_pin: pinTypeEdit === "developer" ? data.has_pin : b.has_developer_pin,
              }
            : b
        )
      );
      setCurrentPinInput("");
      setNewPinInput("");
      notify(
        data.has_pin
          ? `${pinTypeEdit === "staff" ? "Staff" : "Developer"} PIN updated.`
          : `${pinTypeEdit === "staff" ? "Staff" : "Developer"} PIN cleared.`,
        "Security PIN Updated"
      );
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to update PIN");
    } finally {
      setSavingPin(false);
    }
  }

  async function saveLiveApiConfig(silent = false, developerPin?: string): Promise<boolean> {
    if (!selectedBizId) return false;
    const biz = businesses.find((b) => b.id === selectedBizId);
    if (biz?.has_developer_pin && !developerPin) {
      setPinPromptValue("");
      setPinPrompt({
        pinType: "developer",
        title: "Developer PIN Required",
        subtitle: "Enter your Developer PIN to save Live Database API endpoints or API key.",
        onVerified: async (pin) => {
          await saveLiveApiConfig(silent, pin);
        },
      });
      return false;
    }
    setSavingLiveApi(true);
    try {
      const cleanSources = settingsLiveSources
        .map((s) => ({
          name: s.name.trim(),
          url: s.url.trim(),
          description: (s.description || "").trim() || undefined,
          public_read: Boolean(s.public_read) && !SENSITIVE_CUSTOMER_TABLES.has(s.name.trim().toLowerCase()),
        }))
        .filter((s) => s.name && s.url);
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/live-api`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          live_api_sources: cleanSources,
          live_api_key: settingsLiveApiKey.trim() || null,
          live_api_auth_type: settingsLiveAuthType,
          live_api_auth_header: settingsLiveAuthType === "custom_header" ? (settingsLiveAuthHeader.trim() || null) : null,
          developer_pin: developerPin || null,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setBusinesses((prev) =>
        prev.map((b) =>
          b.id === selectedBizId
            ? {
                ...b,
                live_api_sources: data.live_api_sources,
                has_live_api_key: data.has_live_api_key,
                live_api_auth_type: data.live_api_auth_type,
                live_api_auth_header: data.live_api_auth_header,
              }
            : b
        )
      );
      setSettingsLiveApiKey("");
      void loadStaffAndRoles(selectedBizId);
      if (!silent) notify(`Saved ${cleanSources.length} live table endpoint(s).`, "Live API Saved");
      return true;
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to save live API settings");
      return false;
    } finally {
      setSavingLiveApi(false);
    }
  }

  async function runLiveApiTestOnly() {
    if (!selectedBizId) return;
    setTestingLiveApi(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/live-api/test`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const results = Array.isArray(data?.results) ? data.results : [];
      if (results.length === 0) {
        notify("No live table endpoints saved yet.", "Live API Test");
      } else {
        const summary = results
          .map((r: { name: string; ok: boolean; count: number; error?: string }) =>
            r.ok ? `${r.name}: OK (${r.count})` : `${r.name}: Err (${r.error || "failed"})`
          )
          .join(" | ");
        notify(summary, "Live API Test");
      }
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Live API test failed");
    } finally {
      setTestingLiveApi(false);
    }
  }

  async function handleTestLiveApi() {
    if (!selectedBizId) return;
    const biz = businesses.find((b) => b.id === selectedBizId);
    if (biz?.has_developer_pin) {
      setPinPromptValue("");
      setPinPrompt({
        pinType: "developer",
        title: "Developer PIN Required",
        subtitle: "Enter your Developer PIN to save & test Live Database API endpoints.",
        onVerified: async (pin) => {
          setTestingLiveApi(true);
          try {
            const saved = await saveLiveApiConfig(true, pin);
            if (!saved) return;
            await runLiveApiTestOnly();
          } finally {
            setTestingLiveApi(false);
          }
        },
      });
      return;
    }
    setTestingLiveApi(true);
    try {
      const saved = await saveLiveApiConfig(true);
      if (!saved) return;
      await runLiveApiTestOnly();
    } finally {
      setTestingLiveApi(false);
    }
  }

  function handleRemoveTeamMember(userId: number) {
    confirmAction({
      title: "Remove Team Member?",
      message: "Revoke this team member's dashboard access to this business workspace?",
      confirmLabel: "Yes, Remove",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/members/${userId}`, {
            method: "DELETE",
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setTeamMembers((prev) => prev.filter((m) => m.user_id !== userId));
          notify("Team member removed.", "Team Updated");
        } catch {
          notifyError("Failed to remove team member.");
        }
      },
    });
  }

  async function refreshBusinessData(bizId: number) {
    setSyncingBusiness(true);
    setLoadingAnalytics(true);
    setLoadingConversations(true);
    try {
      // Prioritise active Inbox view first so the screen unlocks without waiting on secondary tabs
      await Promise.all([
        loadAnalytics(bizId),
        loadConversations(bizId),
        loadMessages(bizId, customerPhone),
        loadEscalations(bizId),
      ]);
    } finally {
      setSyncingBusiness(false);
    }
    // Load secondary tabs quietly in background after primary Inbox is ready
    void Promise.all([
      loadOrders(bizId),
      loadCatalogSources(bizId),
      loadTeamMembers(bizId),
      loadStaffAndRoles(bizId),
    ]);
  }

  useEffect(() => {
    const saved = window.localStorage.getItem("whatsflow_theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const isDark = saved ? saved === "dark" : prefersDark;
    setDarkMode(isDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, []);

  function toggleTheme() {
    setDarkMode((prev) => {
      const next = !prev;
      document.documentElement.classList.toggle("dark", next);
      window.localStorage.setItem("whatsflow_theme", next ? "dark" : "light");
      return next;
    });
  }

  useEffect(() => {
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const ssoToken = params?.get("sso")?.trim();
    const ssoPartner = params?.get("partner")?.trim();
    if (!ssoToken) {
      void loadBusinesses();
      return;
    }
    (async () => {
      try {
        if (!ssoPartner) {
          window.history.replaceState({}, "", window.location.pathname);
          notifyError("Partner connector slug (?partner=...) is missing from this Single Sign-On link.");
          void loadBusinesses();
          return;
        }
        const ssoUrl = `/api/v1/partners/${encodeURIComponent(ssoPartner)}/sso`;
        const res = await apiFetch(ssoUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token: ssoToken }),
        });
        const data = await res.json();
        window.history.replaceState({}, "", window.location.pathname);
        if (res.ok && data?.token) {
          setOwnerToken(data.token);
          await loadBusinesses();
          if (data.target_business_id) {
            setSelectedBizId(Number(data.target_business_id));
          }
          notify("Signed in via Single Sign-On.", "WhatsFlow AI Unlocked");
          return;
        }
        notifyError(data?.detail || "SSO link could not unlock WhatsFlow AI.");
      } catch {
        notifyError("Unable to verify Single Sign-On ticket.");
      }
      void loadBusinesses();
    })();
  }, []);

  useEffect(() => {
    function handleSessionExpired() {
      clearOwnerToken();
      setAuthStatus((prev) => (prev ? { ...prev, authenticated: false } : prev));
      setSelectedBizId(0);
      setBusinesses([]);
      setOrders([]);
      setCatalogSources([]);
      setConversations([]);
      setAnalytics(null);
      setShowUnlockModal(true);
      pushToast("warning", "Session Expired", "Your Owner Mode session expired. Please unlock again.");
    }
    window.addEventListener("whatsflow:session-expired", handleSessionExpired);
    return () => window.removeEventListener("whatsflow:session-expired", handleSessionExpired);
  }, [pushToast]);

  useEffect(() => {
    return () => {
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        cancelVoiceRef.current = true;
        try {
          mediaRecorderRef.current.stop();
        } catch {
          // ignore
        }
      }
      if (recordTimerRef.current) {
        clearInterval(recordTimerRef.current);
        recordTimerRef.current = null;
      }
      for (const u of voiceNoteBlobUrlsRef.current) {
        URL.revokeObjectURL(u);
      }
      voiceNoteBlobUrlsRef.current = [];
    };
  }, []);

  useEffect(() => {
    const anyModal =
      Boolean(selectedOrder) ||
      showPlatformHelpModal ||
      showHelpModal ||
      showTrashModal ||
      Boolean(learnModal) ||
      Boolean(pinPrompt) ||
      Boolean(renameModal);
    if (!anyModal) return;
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      if (pinPrompt && !pinPromptBusy) setPinPrompt(null);
      else if (learnModal && !savingLearn) setLearnModal(null);
      else if (renameModal && !savingRename) setRenameModal(null);
      else if (showTrashModal) setShowTrashModal(false);
      else if (showHelpModal && !sendingHelp) setShowHelpModal(false);
      else if (showPlatformHelpModal) setShowPlatformHelpModal(false);
      else if (selectedOrder) setSelectedOrder(null);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    selectedOrder,
    showPlatformHelpModal,
    showHelpModal,
    sendingHelp,
    showTrashModal,
    learnModal,
    savingLearn,
    pinPrompt,
    pinPromptBusy,
    renameModal,
    savingRename,
  ]);

  useEffect(() => {
    if (!authChecked || !authStatus?.authenticated || !hasValidSelectedBiz) return;
    msgReqEpochRef.current += 1;
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      cancelVoiceRef.current = true;
      try {
        mediaRecorderRef.current.stop();
      } catch {
        // ignore
      }
    }
    for (const u of voiceNoteBlobUrlsRef.current) {
      URL.revokeObjectURL(u);
    }
    voiceNoteBlobUrlsRef.current = [];
    setCustomerPhone("");
    setMessages([]);
    setConversations([]);
    setOrders([]);
    setEscalations([]);
    setCatalogSources([]);
    setStaffList([]);
    setLiveFacilities([]);
    setBankInputUnlocked(false);
    setSelectedOrder(null);
    setRenameModal(null);
    setLearnModal(null);
    setShowHelpModal(false);
    setShowTrashModal(false);
    setPinPrompt(null);
    setChatAttachment(null);
    setShowAllEscalations(false);
    setOrderPage(1);
    setStaffSearch("");
    setStaffRoleFilter("all");
    setStaffPage(1);
    setStaffTabUnlocked(false);
    setStaffPanelMode("list");
    refreshBusinessData(selectedBizId);
  }, [selectedBizId, hasValidSelectedBiz, authChecked, authStatus?.authenticated]);

  // Fallback poller every 10s ONLY when SSE stream is disconnected
  useEffect(() => {
    if (!authChecked || !authStatus?.authenticated || isDemoSandbox || !hasValidSelectedBiz || activeTab !== "chat") {
      return;
    }
    const timer = setInterval(() => {
      if (liveSseConnectedRef.current) return;
      if (typeof document !== "undefined" && document.hidden) return;
      if (sendingChatRef.current) return;
      apiFetch(`/api/v1/businesses/${selectedBizId}/conversations`)
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          if (Array.isArray(data) && !sendingChatRef.current) setConversations(data);
        })
        .catch(() => {});
      if (customerPhone.trim()) {
        const myEpoch = pollEpochRef.current;
        const targetPhone = customerPhone.trim();
        apiFetch(
          `/api/v1/businesses/${selectedBizId}/messages?customer_phone=${encodeURIComponent(targetPhone)}`
        )
          .then((r) => (r.ok ? r.json() : null))
          .then((data) => {
            if (Array.isArray(data)) {
              setMessages((prev) => {
                if (sendingChatRef.current || pollEpochRef.current !== myEpoch || customerPhoneRef.current.trim() !== targetPhone) return prev;
                if (
                  prev.length === data.length &&
                  prev[prev.length - 1]?.id === data[data.length - 1]?.id &&
                  prev[prev.length - 1]?.content === data[data.length - 1]?.content
                ) {
                  return prev;
                }
                return data;
              });
            }
          })
          .catch(() => {});
      }
    }, 10000);
    return () => clearInterval(timer);
  }, [authChecked, authStatus?.authenticated, isDemoSandbox, selectedBizId, activeTab, customerPhone]);

  // Real-time Server-Sent Events (SSE) stream for instant WhatsApp inbox & order updates
  useEffect(() => {
    if (!authChecked || !authStatus?.authenticated || isDemoSandbox || !hasValidSelectedBiz || activeTab !== "chat") {
      setLiveSseConnected(false);
      return;
    }
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let retryDelayMs = 4000;
    let controller = new AbortController();

    async function connectSse() {
      if (cancelled || (typeof document !== "undefined" && document.hidden)) return;
      controller = new AbortController();
      try {
        const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/events`, {
          signal: controller.signal,
          headers: { Accept: "text/event-stream" },
        });
        if (!res.ok || !res.body) throw new Error(`SSE HTTP ${res.status}`);
        retryDelayMs = 4000;
        if (!cancelled) setLiveSseConnected(true);
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!cancelled) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";
          for (const frame of frames) {
            const dataLine = frame
              .split("\n")
              .find((l) => l.startsWith("data:"));
            if (!dataLine) continue;
            try {
              const evt = JSON.parse(dataLine.slice(5).trim()) as {
                type?: string;
                customer_phone?: string;
                has_order?: boolean;
                has_escalation?: boolean;
              };
              if (!sendingChatRef.current) {
                void loadConversations(selectedBizId, true);
              }
              void loadAnalytics(selectedBizId, true);
              if (evt.has_order) void loadOrders(selectedBizId);
              if (evt.has_escalation) void loadEscalations(selectedBizId);
              const activePhone = customerPhoneRef.current.trim();
              if (activePhone && (!evt.customer_phone || evt.customer_phone === activePhone)) {
                const myEpoch = pollEpochRef.current;
                apiFetch(
                  `/api/v1/businesses/${selectedBizId}/messages?customer_phone=${encodeURIComponent(activePhone)}`
                )
                  .then((r) => (r.ok ? r.json() : null))
                  .then((rows) => {
                    if (!Array.isArray(rows)) return;
                    setMessages((prev) => {
                      if (sendingChatRef.current || pollEpochRef.current !== myEpoch || customerPhoneRef.current.trim() !== activePhone) return prev;
                      return rows;
                    });
                  })
                  .catch(() => {});
              }
            } catch {
              // ignore malformed SSE frame
            }
          }
        }
      } catch {
        // silent reconnect
      } finally {
        if (!cancelled) {
          setLiveSseConnected(false);
          if (typeof document === "undefined" || !document.hidden) {
            const waitMs = retryDelayMs;
            retryDelayMs = Math.min(30000, Math.round(retryDelayMs * 1.8));
            retryTimer = setTimeout(() => {
              if (!cancelled) void connectSse();
            }, waitMs);
          }
        }
      }
    }

    function handleVisibilityChange() {
      if (cancelled || typeof document === "undefined") return;
      if (!document.hidden && !liveSseConnectedRef.current) {
        if (retryTimer) {
          clearTimeout(retryTimer);
          retryTimer = null;
        }
        retryDelayMs = 4000;
        void connectSse();
      }
    }

    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleVisibilityChange);
    }
    void connectSse();
    return () => {
      cancelled = true;
      setLiveSseConnected(false);
      controller.abort();
      if (retryTimer) clearTimeout(retryTimer);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
    };
  }, [authChecked, authStatus?.authenticated, isDemoSandbox, hasValidSelectedBiz, selectedBizId, activeTab]);

  useEffect(() => {
    const biz = businesses.find((b) => b.id === selectedBizId);
    if (!biz) return;
    setSettingsTone(biz.ai_tone || "friendly_lagos");
    const parsedEscalationPhones = (biz.escalation_phone || "")
      .split(/[,;\n]+/)
      .map((s) => s.trim())
      .filter(Boolean)
      .map((p) => splitPhoneAndDialCode(p));
    setSettingsEscalationEntries(
      parsedEscalationPhones.length > 0 ? parsedEscalationPhones : [{ dialCode: "+234", local: "" }]
    );
    setSettingsWelcome(biz.welcome_message || "");
    setSettingsPhoneId("");
    setSettingsWhatsappDisplayNumber(biz.whatsapp_display_number || "");
    setSettingsPaymentMode(biz.payment_mode || "bank_transfer");
    setSettingsBankDetails(biz.bank_details || "");
    setSettingsOwnerName(biz.owner_name || "");
    setSettingsBusinessSummary(biz.business_summary || "");
    setSettingsBizName(biz.name || "");
    setSettingsStoreCode(biz.store_code || "");
    const rawInd = (biz.industry || "retail").trim();
    const matchedOpt = INDUSTRY_OPTIONS.find(
      (opt) => opt.value.toLowerCase() === rawInd.toLowerCase() || opt.label.toLowerCase() === rawInd.toLowerCase()
    );
    setSettingsBizIndustry(matchedOpt ? matchedOpt.value : rawInd);
    setSettingsIndustryQuery(matchedOpt ? matchedOpt.label : rawInd);
    const parsedStages = (biz.escalation_stages ?? "serious_buyer,urgent_or_complaint,human_requested")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    setSettingsEscalationStages(parsedStages);
    setSettingsAutoRemindHours(biz.auto_remind_hours ?? 0);
    setSettingsLiveProductsUrl(biz.live_products_url || "");
    setSettingsLiveSalesUrl(biz.live_sales_url || "");
    setSettingsLiveSources(
      Array.isArray(biz.live_api_sources)
        ? biz.live_api_sources.map((s) => ({
            name: s.name || "",
            url: s.url || "",
            description: s.description || "",
            public_read: Boolean(s.public_read),
          }))
        : []
    );
    const normalizedBaselineSources = Array.isArray(biz.live_api_sources)
      ? biz.live_api_sources.map((s) => ({
          name: (s.name || "").trim(),
          url: (s.url || "").trim(),
          description: (s.description || "").trim(),
          public_read: Boolean(s.public_read),
        }))
      : [];
    savedDevBaselineRef.current = {
      displayNumber: (biz.whatsapp_display_number || "").trim(),
      webhookUrl: (biz.webhook_url || "").trim(),
      liveProductsUrl: (biz.live_products_url || "").trim(),
      liveSalesUrl: (biz.live_sales_url || "").trim(),
      liveSourcesJson: JSON.stringify(normalizedBaselineSources),
    };
    setSettingsLiveApiKey("");
    setSettingsLiveAuthType(biz.live_api_auth_type || "x_api_key");
    setSettingsLiveAuthHeader(biz.live_api_auth_header || "");
    setSettingsWebhookUrl(biz.webhook_url || "");
    setSettingsWebhookSecret("");
    const bizLiveSources = Array.isArray(biz.live_api_sources) ? biz.live_api_sources : [];
    const matchedBranchSrc = bizLiveSources.find((s) =>
      [
        "branches", "facilities", "warehouses", "stores", "locations",
        "clinics", "offices", "sites", "outlets", "hubs", "depots", "departments",
      ].includes((s.name || "").toLowerCase())
    );
    const matchedStaffSrc = bizLiveSources.find((s) =>
      [
        "staff", "staff_members", "employees", "team", "members",
        "doctors", "nurses", "technicians", "agents", "reps", "personnel", "workers",
      ].includes((s.name || "").toLowerCase())
    );
    setStaffBranchesUrlInput(matchedBranchSrc?.url || "");
    setStaffApiUrlInput(matchedStaffSrc?.url || "");
    const hintPhone = (biz.whatsapp_display_number || (biz.escalation_phone || "").split(/[,;\n]+/)[0] || "").trim();
    const detectedBizDial = hintPhone ? splitPhoneAndDialCode(hintPhone).dialCode : "";
    setStaffSyncCountryCode(detectedBizDial);
    if (detectedBizDial) setStaffCountryCode(detectedBizDial);
    setLiveFacilities([]);
  }, [businesses, selectedBizId]);

  async function handleTestWebhook() {
    if (!selectedBizId || testingWebhook) return;
    setTestingWebhook(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/webhook/test`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (data.ok) {
        notify(`Webhook test succeeded (HTTP ${data.status_code}).`, "Webhook Active");
      } else {
        notifyError(`Webhook test failed: ${data.error || "unreachable"}`);
      }
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Webhook test failed");
    } finally {
      setTestingWebhook(false);
    }
  }

  async function executeTogglePublicWidget(enable: boolean) {
    if (!activeBiz || togglingWidget) return;
    setTogglingWidget(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${activeBiz.id}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ai_tone: activeBiz.ai_tone || "friendly_lagos",
          welcome_message: activeBiz.welcome_message || "Hello! How can I help you today?",
          payment_mode: activeBiz.payment_mode || "bank_transfer",
          owner_name: activeBiz.owner_name || "Business Owner",
          enable_public_widget: enable,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not update website widget setting");
      setBusinesses((prev) => prev.map((b) => (b.id === data.id ? data : b)));
      notify(enable ? "Website chat widget enabled! Copy the embed code below." : "Website chat widget disabled.", "Website Widget");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Widget update failed");
    } finally {
      setTogglingWidget(false);
    }
  }

  function handleTogglePublicWidget() {
    if (!activeBiz || togglingWidget) return;
    const enable = !activeBiz.widget_key;
    confirmAction({
      title: enable ? "Enable Website Chat Widget?" : "Disable Website Chat Widget?",
      message: enable
        ? `Activate the embeddable website chat widget for "${activeBiz.name}"? Anyone visiting pages with the embed script will be able to chat with the AI.`
        : `Deactivate the embedded website chat widget for "${activeBiz.name}"? Visitors on your site will no longer see it.`,
      confirmLabel: enable ? "Yes, Enable Widget" : "Yes, Disable Widget",
      variant: enable ? "emerald" : "warning",
      onConfirm: () => executeTogglePublicWidget(enable),
    });
  }

  async function saveSettingsPatch(opts?: {
    sectionKey?: string;
    title?: string;
    message?: string;
    developerPin?: string;
  }) {
    const active = businesses.find((b) => b.id === selectedBizId);
    const partnerLocked = Boolean(active?.is_partner_store || active?.external_store_id || active?.partner_slug);
    if (!partnerLocked && settingsOwnerName.trim().length < 2) {
      notifyError("Business Owner Name is required (at least 2 characters).");
      return;
    }
    const currentSourcesJson = JSON.stringify(
      settingsLiveSources.map((s) => ({
        name: (s.name || "").trim(),
        url: (s.url || "").trim(),
        description: (s.description || "").trim(),
        public_read: Boolean(s.public_read),
      }))
    );
    const touchesDevSettings =
      Boolean(settingsPhoneId.trim()) ||
      Boolean(settingsLiveApiKey.trim()) ||
      Boolean(settingsWebhookSecret.trim()) ||
      settingsWhatsappDisplayNumber.trim() !== savedDevBaselineRef.current.displayNumber ||
      settingsWebhookUrl.trim() !== savedDevBaselineRef.current.webhookUrl ||
      settingsLiveProductsUrl.trim() !== savedDevBaselineRef.current.liveProductsUrl ||
      settingsLiveSalesUrl.trim() !== savedDevBaselineRef.current.liveSalesUrl ||
      currentSourcesJson !== savedDevBaselineRef.current.liveSourcesJson;
    if (!partnerLocked && active?.has_developer_pin && touchesDevSettings && !opts?.developerPin) {
      setPinPromptValue("");
      setPinPrompt({
        pinType: "developer",
        title: "Developer PIN Required",
        subtitle: "Enter your Developer PIN before saving WhatsApp Connection, Webhook, or Live Database API settings.",
        onVerified: async (pin) => {
          await saveSettingsPatch({ ...opts, developerPin: pin });
        },
      });
      return;
    }
    if (opts?.sectionKey) {
      setSavingSectionKey(opts.sectionKey);
    } else {
      setSavingSettings(true);
    }
    const formattedEscalationList = Array.from(
      new Set(
        settingsEscalationEntries
          .map((entry) => formatPhoneWithDialCode(entry.local, entry.dialCode))
          .filter(Boolean)
      )
    );
    const payloadBody = partnerLocked
      ? {
          industry: (settingsBizIndustry || settingsIndustryQuery).trim() || undefined,
          ai_tone: settingsTone,
          welcome_message: settingsWelcome.trim() || "Hello! How can I help you today?",
          escalation_phone: formattedEscalationList.join(", ") || null,
          payment_mode: settingsPaymentMode,
          bank_details: settingsBankDetails.trim() || null,
          business_summary: settingsBusinessSummary.trim() || null,
          escalation_stages: settingsEscalationStages.join(","),
          auto_remind_hours: settingsAutoRemindHours,
        }
      : {
          name: settingsBizName.trim() || undefined,
          industry: (settingsBizIndustry || settingsIndustryQuery).trim() || undefined,
          ai_tone: settingsTone,
          welcome_message: settingsWelcome.trim() || "Hello! How can I help you today?",
          escalation_phone: formattedEscalationList.join(", ") || null,
          whatsapp_phone_id: settingsPhoneId.trim() || null,
          whatsapp_display_number: settingsWhatsappDisplayNumber.trim(),
          payment_mode: settingsPaymentMode,
          bank_details: settingsBankDetails.trim() || null,
          owner_name: settingsOwnerName.trim(),
          business_summary: settingsBusinessSummary.trim() || null,
          escalation_stages: settingsEscalationStages.join(","),
          auto_remind_hours: settingsAutoRemindHours,
          live_products_url: settingsLiveProductsUrl.trim() || null,
          live_sales_url: settingsLiveSalesUrl.trim() || null,
          live_api_sources: settingsLiveSources
            .map((s) => ({
              name: s.name.trim(),
              url: s.url.trim(),
              description: (s.description || "").trim() || undefined,
              public_read: Boolean(s.public_read) && !SENSITIVE_CUSTOMER_TABLES.has(s.name.trim().toLowerCase()),
            }))
            .filter((s) => s.name && s.url),
          live_api_key: settingsLiveApiKey.trim() || null,
          live_api_auth_type: settingsLiveAuthType,
          live_api_auth_header: settingsLiveAuthType === "custom_header" ? (settingsLiveAuthHeader.trim() || null) : null,
          webhook_url: settingsWebhookUrl.trim() || "",
          webhook_secret: settingsWebhookSecret.trim() || null,
          developer_pin: opts?.developerPin || null,
        };
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payloadBody),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || "Failed to save settings");
      }
      const updated: Business = await res.json();
      setBusinesses((prev) => prev.map((b) => (b.id === updated.id ? updated : b)));
      setSettingsPhoneId("");
      setSettingsLiveApiKey("");
      setSettingsWebhookSecret("");
      notify(opts?.message || "Business & AI settings saved.", opts?.title || "Settings Saved");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSavingSettings(false);
      setSavingSectionKey(null);
    }
  }

  async function handleSaveBusinessSettings(e: React.FormEvent, developerPin?: string) {
    e.preventDefault();
    await saveSettingsPatch({ developerPin });
  }

  function handleDeleteBusiness() {
    if (!activeBiz) return;
    confirmAction({
      title: `Delete "${activeBiz.name}"?`,
      message: `This will permanently delete "${activeBiz.name}", all its chats, orders, and catalog files. This cannot be undone.`,
      confirmLabel: "Yes, Delete Store",
      cancelLabel: "Keep Store",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(`/api/v1/businesses/${activeBiz.id}`, { method: "DELETE" });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || "Could not delete business");
          const remaining = businesses.filter((b) => b.id !== activeBiz.id);
          setBusinesses(remaining);
          if (remaining.length > 0) {
            setSelectedBizId(remaining[0].id);
          } else {
            setSelectedBizId(0);
            setOrders([]);
            setCatalogSources([]);
            setConversations([]);
            setAnalytics(null);
          }
          notify(`Deleted "${activeBiz.name}".`, "Store Removed");
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Delete failed");
        }
      },
    });
  }

  function handleDeleteMessage(messageId: number) {
    confirmAction({
      title: "Delete Message (Delete for Me)?",
      message: "Remove this message from your store inbox? A soft-deleted backup is kept in the backend.",
      confirmLabel: "Delete Message",
      cancelLabel: "Cancel",
      variant: "danger",
      onConfirm: async () => {
        const prevMessages = messages;
        setMessages((prev) => prev.filter((m) => m.id !== messageId));
        try {
          const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/messages/${messageId}`, {
            method: "DELETE",
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          void loadConversations(selectedBizId, true);
          void loadAnalytics(selectedBizId, true);
          notify("Message removed from store inbox.", "Message Deleted");
        } catch {
          setMessages(prevMessages);
          notifyError("Failed to delete message.");
        }
      },
    });
  }

  function handleDeleteThread(phone: string) {
    confirmAction({
      title: "Clear for Store (Delete for Me)?",
      message: `Remove ${phone} from your store inbox and reset AI memory? The customer still keeps their chat history on their WhatsApp phone, and a soft-deleted backup is kept in the backend.`,
      confirmLabel: "Clear for Store",
      cancelLabel: "Cancel",
      variant: "danger",
      onConfirm: async () => {
        const prevConvs = conversations;
        setConversations((prev) => prev.filter((c) => c.customer_phone !== phone));
        if (customerPhone === phone) setMessages([]);
        try {
          const res = await apiFetch(
            `/api/v1/businesses/${selectedBizId}/messages?customer_phone=${encodeURIComponent(phone)}`,
            { method: "DELETE" }
          );
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          void loadAnalytics(selectedBizId, true);
          notify(`Deleted chat with ${phone}.`, "Chat Deleted");
        } catch {
          setConversations(prevConvs);
          notifyError("Failed to delete conversation.");
        }
      },
    });
  }

  function handleToggleAiPause(phone: string, nextPaused: boolean) {
    confirmAction({
      title: nextPaused ? "Pause AI & Reply as Store?" : "Resume AI for This Chat?",
      message: nextPaused
        ? `The AI will stop replying automatically to ${phone} on WhatsApp, and your dashboard will switch to Reply as Store mode so you can message them directly.`
        : `The AI sales assistant will resume replying automatically to ${phone}.`,
      confirmLabel: nextPaused ? "Pause AI & Reply as Store" : "Yes, Resume AI",
      cancelLabel: "Cancel",
      variant: nextPaused ? "warning" : "emerald",
      onConfirm: async () => {
        setConversations((prev) =>
          prev.map((c) => (c.customer_phone === phone ? { ...c, ai_paused: nextPaused } : c))
        );
        if (nextPaused) {
          setComposerMode("human_reply");
        } else {
          setComposerMode("customer_ai");
        }
        try {
          const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/conversations/ai-toggle`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ customer_phone: phone, ai_paused: nextPaused }),
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          notify(
            nextPaused
              ? `AI paused for ${phone}. Switched to Reply as Store.`
              : `AI resumed for ${phone}.`,
            nextPaused ? "Reply as Store Active" : "AI Active"
          );
        } catch {
          setConversations((prev) =>
            prev.map((c) => (c.customer_phone === phone ? { ...c, ai_paused: !nextPaused } : c))
          );
          if (nextPaused) {
            setComposerMode("customer_ai");
          } else {
            setComposerMode("human_reply");
          }
          notifyError("Could not update AI status for this chat.");
        }
      },
    });
  }

  async function handleRenameContact(e: React.FormEvent) {
    e.preventDefault();
    if (!renameModal) return;
    setSavingRename(true);
    try {
      const cleanName = renameModal.name.trim();
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/conversations/rename`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ customer_phone: renameModal.phone, customer_name: cleanName }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConversations((prev) =>
        prev.map((c) => (c.customer_phone === renameModal.phone ? { ...c, customer_name: cleanName || null } : c))
      );
      if (cleanName) {
        setOrders((prev) =>
          prev.map((o) => (o.customer_phone === renameModal.phone ? { ...o, customer_name: cleanName } : o))
        );
      }
      setRenameModal(null);
      notify(cleanName ? `Contact renamed to ${cleanName}.` : "Contact name cleared.", "Contact Updated");
    } catch {
      notifyError("Could not update contact name.");
    } finally {
      setSavingRename(false);
    }
  }

  function handleRemindOrder(order: Order) {
    confirmAction({
      title: `Send Payment Reminder?`,
      message: `Send a polite WhatsApp payment reminder to ${order.customer_name || order.customer_phone} for Order #${order.id} (${formatNgn(order.amount_ngn)})?`,
      confirmLabel: "Send Reminder",
      cancelLabel: "Cancel",
      variant: "emerald",
      onConfirm: async () => {
        try {
          const res = await apiFetch(`/api/v1/orders/${order.id}/remind`, { method: "POST" });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || "Failed to send reminder");
          if (customerPhone === order.customer_phone) {
            void loadMessages(selectedBizId, order.customer_phone);
          }
          notify(
            data.sent_via_whatsapp_cloud
              ? `Payment reminder sent via WhatsApp to ${order.customer_phone}.`
              : `Reminder saved to chat for ${order.customer_phone}.`,
            "Reminder Sent"
          );
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Reminder failed");
        }
      },
    });
  }

  useLayoutEffect(() => {
    if (activeTab !== "chat" || loadingMessages) return;
    const container = chatContainerRef.current;
    if (!container) return;
    const distanceFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
    if (forceScrollRef.current) {
      forceScrollRef.current = false;
      container.scrollTop = container.scrollHeight;
      requestAnimationFrame(() => {
        container.scrollTop = container.scrollHeight;
        setShowScrollBottom(false);
      });
    } else if (distanceFromBottom < 140) {
      requestAnimationFrame(() => {
        container.scrollTo({ top: container.scrollHeight, behavior: "smooth" });
        setShowScrollBottom(false);
      });
    } else if (messages.length > 0) {
      setShowScrollBottom(true);
    }
  }, [messages, loadingMessages, sendingChat, activeTab]);

  async function handleEscalateApproval() {
    if (!selectedBizId || escalatingApproval) return;
    setEscalatingApproval(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/escalate-approval`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: "Owner requested fast-track business approval." }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to escalate approval request");
      setBusinesses((prev) =>
        prev.map((b) => (b.id === selectedBizId ? { ...b, approval_escalated: true } : b))
      );
      notify(data.message || "Super Admin has been notified to review your business.", "Escalated to Admin");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Escalation failed");
    } finally {
      setEscalatingApproval(false);
    }
  }

  async function handleRequestHelp(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedBizId || !helpMessage.trim() || sendingHelp) return;
    setSendingHelp(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/request-help`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: helpTopic.trim() || "general",
          message: helpMessage.trim(),
          allow_admin_access: helpAllowAccess,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to send setup help request");
      setHelpMessage("");
      setShowHelpModal(false);
      notify(data.message || "Setup help request sent to Super Admin.", "Request Sent");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Failed to submit help request");
    } finally {
      setSendingHelp(false);
    }
  }

  async function startVoiceRecording() {
    if (isDemoSandbox || !customerPhone.trim() || sendingChat || recordingVoice) return;
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      notifyError("Voice recording is not supported in this browser.", "Mic Unavailable");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      audioChunksRef.current = [];
      cancelVoiceRef.current = false;
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) audioChunksRef.current.push(ev.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        if (recordTimerRef.current) {
          clearInterval(recordTimerRef.current);
          recordTimerRef.current = null;
        }
        setRecordingVoice(false);
        setRecordingSeconds(0);
        if (cancelVoiceRef.current || audioChunksRef.current.length === 0) return;

        const mimeType = recorder.mimeType || "audio/webm";
        const blob = new Blob(audioChunksRef.current, { type: mimeType });
        if (blob.size < 800) {
          notifyError("Voice note was too short. Please speak clearly for at least 1 second.", "Recording Too Short");
          return;
        }
        const localAudioUrl = URL.createObjectURL(blob);
        voiceNoteBlobUrlsRef.current.push(localAudioUrl);
        const ext = mimeType.includes("ogg") ? "ogg" : mimeType.includes("mp4") ? "mp4" : "webm";
        const formData = new FormData();
        formData.append("business_id", String(selectedBizId));
        formData.append("customer_phone", customerPhone.trim());
        formData.append("composer_mode", composerMode);
        formData.append("audio", blob, `voicenote.${ext}`);

        forceScrollRef.current = true;
        setSendingChat(true);
        try {
          const res = await apiFetch("/api/v1/chat/voice", { method: "POST", body: formData });
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || `HTTP ${res.status}`);
          }
          const data = await res.json();
          if (composerMode === "human_reply") {
            setMessages((prev) => [
              ...prev,
              {
                role: "assistant",
                content: data.content,
                created_at: data.created_at || new Date().toISOString(),
                media_url: data.media_url,
                local_audio_url: localAudioUrl,
              },
            ]);
          } else {
            const nowIso = new Date().toISOString();
            setMessages((prev) => [
              ...prev,
              {
                role: "user",
                content: data.user_message || `[Voice Note]: ${data.transcript}`,
                created_at: nowIso,
                media_url: data.media_url,
                local_audio_url: localAudioUrl,
              },
              {
                role: "assistant",
                content: data.reply,
                created_at: data.created_at || nowIso,
                order_created: data.order_created,
              },
            ]);
            if (data.order_created) {
              loadOrders(selectedBizId);
              notify(`New Order #${data.order_created.order_id} captured!`, "Order Captured");
            }
            if (data.escalation_alert) {
              notify(
                `Stage: ${data.escalation_alert.stage_label} -> ${data.escalation_alert.target_phone}`,
                data.escalation_sent ? "WhatsApp Escalation Sent" : "Escalation Alert Triggered"
              );
            }
          }
          loadConversations(selectedBizId);
          loadAnalytics(selectedBizId);
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Voice note failed", "Voice Error");
        } finally {
          setSendingChat(false);
          chatInputRef.current?.focus();
        }
      };

      recorder.start();
      setRecordingVoice(true);
      setRecordingSeconds(0);
      recordTimerRef.current = setInterval(() => {
        setRecordingSeconds((s) => s + 1);
      }, 1000);
    } catch {
      notifyError("Microphone permission denied or unavailable.", "Mic Permission Needed");
    }
  }

  function stopVoiceRecording(cancel = false) {
    cancelVoiceRef.current = cancel;
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
  }

  async function handleSendMessage(e: React.FormEvent) {
    e.preventDefault();
    if ((!chatInput.trim() && !chatAttachment) || sendingChat) return;
    const text = chatInput.trim();
    const attached = chatAttachment;
    const phone = customerPhone.trim();
    if (!isDemoSandbox && !phone) return;
    let appendedOptimisticUser = false;
    forceScrollRef.current = true;
    sendingChatRef.current = true;
    pollEpochRef.current += 1;
    setChatInput("");
    if (chatInputRef.current) chatInputRef.current.style.height = "auto";
    setChatAttachment(null);
    setSendingChat(true);

    try {
      if (!isDemoSandbox && attached) {
        if (composerMode === "human_reply") {
          const displayAgent = `[Sent Attachment: ${attached.name}]${text ? ` ${text}` : ""}`;
          appendedOptimisticUser = true;
          setMessages((prev) => [...prev, { role: "assistant", content: displayAgent, created_at: new Date().toISOString() }]);
          const formData = new FormData();
          formData.append("customer_phone", phone);
          formData.append("caption", text);
          formData.append("file", attached);
          const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/messages/manual-media`, {
            method: "POST",
            body: formData,
          });
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || `HTTP ${res.status}`);
          }
          const data = await res.json();
          setMessages((prev) => [
            ...prev.slice(0, -1),
            {
              role: "assistant",
              content: data.content || displayAgent,
              created_at: data.created_at || new Date().toISOString(),
              media_url: data.media_url,
              media_mime: data.media_mime,
              media_name: data.filename || attached.name,
            },
          ]);
          loadConversations(selectedBizId);
          loadAnalytics(selectedBizId);
          return;
        }
        const displayUser = `[Attached: ${attached.name}]${text ? ` ${text}` : ""}`;
        appendedOptimisticUser = true;
        setMessages((prev) => [...prev, { role: "user", content: displayUser, created_at: new Date().toISOString() }]);
        const formData = new FormData();
        formData.append("business_id", String(selectedBizId));
        formData.append("customer_phone", phone);
        formData.append("caption", text);
        formData.append("file", attached);
        const res = await apiFetch("/api/v1/chat/attachment", { method: "POST", body: formData });
        if (!res.ok) {
          const errBody = await res.json().catch(() => ({}));
          throw new Error(errBody.detail || `HTTP ${res.status}`);
        }
        const data = await res.json();
        setMessages((prev) => [
          ...prev.slice(0, -1),
          {
            role: "user",
            content: displayUser,
            created_at: new Date().toISOString(),
            media_url: data.media_url,
            media_mime: data.media_mime,
            media_name: data.filename,
          },
          {
            role: "assistant",
            content: data.reply,
            created_at: data.created_at || new Date().toISOString(),
            order_created: data.order_created,
          },
        ]);
        loadConversations(selectedBizId);
        loadAnalytics(selectedBizId);
        void loadEscalations(selectedBizId);
        if (data.order_created) {
          loadOrders(selectedBizId);
          notify(`New Order #${data.order_created.order_id} captured!`, "Order Captured");
        }
        if (data.escalation_alert) {
          notify(
            `Stage: ${data.escalation_alert.stage_label} -> ${data.escalation_alert.target_phone}`,
            data.escalation_sent ? "WhatsApp Escalation Sent" : "Escalation Alert Triggered"
          );
        }
        return;
      }
      if (isDemoSandbox) {
        const nextHistory = [...messages, { role: "user" as const, content: text, created_at: new Date().toISOString() }];
        appendedOptimisticUser = true;
        setMessages(nextHistory);
        const res = await apiFetch("/api/v1/demo/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            message: text,
            ai_tone: settingsTone,
            history: messages.slice(-6).map((m) => ({ role: m.role, content: m.content })),
          }),
        });
        if (!res.ok) {
          const errBody = await res.json().catch(() => ({}));
          throw new Error(errBody.detail || `HTTP ${res.status}`);
        }
        const data = await res.json();
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: data.reply,
            created_at: new Date().toISOString(),
            order_created: data.order_created,
          },
        ]);
        if (data.order_created) {
          notify(`Simulated Demo Order #${data.order_created.order_id} captured (sandbox only)!`, "Demo Order");
        }
      } else if (composerMode === "human_reply") {
        const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/messages/manual`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ customer_phone: phone, message: text }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content: data.content, created_at: data.created_at || new Date().toISOString() },
        ]);
        loadConversations(selectedBizId);
        loadAnalytics(selectedBizId);
        void loadEscalations(selectedBizId);
      } else {
        appendedOptimisticUser = true;
        setMessages((prev) => [...prev, { role: "user", content: text, created_at: new Date().toISOString() }]);
        const res = await apiFetch("/api/v1/chat/simulate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            business_id: selectedBizId,
            customer_phone: phone,
            message: text,
          }),
        });
        if (!res.ok) {
          const errBody = await res.json().catch(() => ({}));
          throw new Error(errBody.detail || `HTTP ${res.status}`);
        }
        const data = await res.json();
        forceScrollRef.current = true;
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: data.reply,
            created_at: data.created_at || new Date().toISOString(),
            order_created: data.order_created,
          },
        ]);
        loadConversations(selectedBizId);
        loadAnalytics(selectedBizId);
        void loadEscalations(selectedBizId);
        if (data.order_created) {
          loadOrders(selectedBizId);
          notify(`New Order #${data.order_created.order_id} captured!`, "Order Captured");
        }
        if (data.escalation_alert) {
          notify(
            `Stage: ${data.escalation_alert.stage_label} -> ${data.escalation_alert.target_phone}`,
            data.escalation_sent ? "WhatsApp Escalation Sent" : "Escalation Alert Triggered"
          );
        }
      }
    } catch (err) {
      if (appendedOptimisticUser) {
        setMessages((prev) => prev.slice(0, -1));
      }
      setChatInput(text);
      notifyError(err instanceof Error ? err.message : "Message failed", "Reply Failed");
      } finally {
      pollEpochRef.current += 1;
      sendingChatRef.current = false;
      setSendingChat(false);
      chatInputRef.current?.focus();
    }
  }

  function handleClearChat() {
    confirmAction({
      title: "Clear for Store (Delete for Me)?",
      message: isDemoSandbox
        ? "Clear the sample demo chat messages?"
        : `Clear chat history with ${customerPhone} from your store dashboard and reset AI memory? The customer keeps their WhatsApp messages on their phone, and a soft-deleted backup remains in the backend.`,
      confirmLabel: "Clear for Store",
      cancelLabel: "Keep Messages",
      variant: "warning",
      onConfirm: async () => {
        if (isDemoSandbox) {
          setMessages([]);
          notify("Demo chat cleared.", "Chat Cleared");
          return;
        }
        const prevMessages = messages;
        const targetPhone = customerPhone;
        setMessages([]);
        setClearingChat(true);
        try {
          const res = await apiFetch(
            `/api/v1/businesses/${selectedBizId}/messages?customer_phone=${encodeURIComponent(targetPhone)}`,
            { method: "DELETE" }
          );
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setConversations((prev) => prev.filter((c) => c.customer_phone !== targetPhone));
          void loadConversations(selectedBizId, true);
          void loadAnalytics(selectedBizId, true);
          notify(`Chat history cleared for ${targetPhone}.`, "Chat Cleared");
        } catch {
          setMessages(prevMessages);
          notifyError("Failed to clear chat history.");
        } finally {
          setClearingChat(false);
        }
      },
    });
  }

  function handleSelectConversation(phone: string) {
    setCustomerPhone(phone);
    setMobileShowList(false);
    const conv = conversations.find((c) => c.customer_phone === phone);
    setComposerMode(conv?.ai_paused ? "human_reply" : "customer_ai");
    if (conv?.ai_paused) setChatAttachment(null);
    loadMessages(selectedBizId, phone);
    setTimeout(() => chatInputRef.current?.focus(), 60);
  }

  function handleStartNewPhone(e: React.FormEvent) {
    e.preventDefault();
    const phone = formatPhoneWithDialCode(newPhoneInput, newPhoneCountryCode);
    if (!phone) return;
    setNewPhoneInput("");
    handleSelectConversation(phone);
  }

  async function handleImportTextFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.name.toLowerCase().endsWith(".pdf")) {
      setPdfFile(file);
      setCatalogFilename(file.name);
      notify(`Selected PDF "${file.name}". Click "Upload & Index PDF" to process it.`, "PDF Selected");
      return;
    }
    try {
      const content = await file.text();
      setCatalogFilename(file.name);
      setCatalogText(content);
      notify(`Loaded "${file.name}" into the editor. Review and click "Save & Index Text Catalog".`, "File Loaded");
    } catch {
      notifyError("Could not read that file as text. Use the PDF uploader for PDFs.");
    }
  }

  async function handleSaveCatalogText(e: React.FormEvent) {
    e.preventDefault();
    if (!catalogText.trim()) return;
    setSavingCatalog(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/catalog/text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: catalogFilename.trim() || "price_list.txt", raw_text: catalogText }),
      });
      if (!res.ok) throw new Error("Failed to index text catalog");
      const data = await res.json();
      setCatalogText("");
      await loadCatalogSources(selectedBizId);
      await loadAnalytics(selectedBizId);
      notify(`Indexed ${data.chunks_stored} chunks for ${data.filename}.`, "Catalog Indexed");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setSavingCatalog(false);
    }
  }

  async function handleUploadCatalogPdf(e: React.FormEvent) {
    e.preventDefault();
    if (!pdfFile) return;
    setSavingCatalog(true);
    try {
      const formData = new FormData();
      formData.append("file", pdfFile);
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/catalog/pdf`, {
        method: "POST",
        body: formData,
      });
      if (!res.ok) throw new Error("Failed to index PDF catalog");
      const data = await res.json();
      setPdfFile(null);
      await loadCatalogSources(selectedBizId);
      await loadAnalytics(selectedBizId);
      notify(`Uploaded ${data.filename} (${data.chunks_stored} chunks).`, "PDF Indexed");
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "PDF upload failed");
    } finally {
      setSavingCatalog(false);
    }
  }

  async function handleImportCatalogUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!catalogUrl.trim()) return;
    setSavingCatalog(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/catalog/url`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: catalogUrl.trim(),
          filename: catalogFilename.trim() || undefined,
          follow_links: catalogUrlFollow,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Website import failed");
      setCatalogUrl("");
      await loadCatalogSources(selectedBizId);
      await loadAnalytics(selectedBizId);
      notify(
        `Imported ${data.pages_indexed?.length || 1} page(s) (${data.chunks_stored} chunks) into ${data.filename}.`,
        "Website Knowledge Indexed"
      );
    } catch (err) {
      notifyError(err instanceof Error ? err.message : "Website import failed");
    } finally {
      setSavingCatalog(false);
    }
  }

  function handleDeleteCatalog(filename: string) {
    confirmAction({
      title: "Delete Catalog File?",
      message: `Remove "${filename}" from this business's AI knowledge base?`,
      confirmLabel: "Yes, Delete",
      cancelLabel: "Cancel",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(
            `/api/v1/businesses/${selectedBizId}/catalog/${encodeURIComponent(filename)}`,
            { method: "DELETE" }
          );
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setCatalogSources((prev) => prev.filter((c) => c.filename !== filename));
          loadAnalytics(selectedBizId);
          notify(`Removed "${filename}".`, "Catalog Removed");
        } catch {
          notifyError("Failed to delete catalog source.");
        }
      },
    });
  }

  async function handleStatusChange(orderId: number, status: Order["payment_status"]) {
    const prevOrders = orders;
    const prevSelected = selectedOrder;
    setOrders((prev) => prev.map((o) => (o.id === orderId ? { ...o, payment_status: status } : o)));
    if (selectedOrder && selectedOrder.id === orderId) {
      setSelectedOrder({ ...selectedOrder, payment_status: status });
    }
    try {
      const res = await apiFetch(`/api/v1/orders/${orderId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ payment_status: status }),
      });
      if (!res.ok) throw new Error("Failed to update status");
      loadAnalytics(selectedBizId);
      notify(`Order #${orderId} updated to ${status}.`, "Order Updated");
    } catch (err) {
      setOrders(prevOrders);
      setSelectedOrder(prevSelected);
      notifyError(err instanceof Error ? err.message : "Status update failed");
    }
  }

  function handleDeleteOrder(orderId: number) {
    confirmAction({
      title: `Delete Order #${orderId}?`,
      message: `Are you sure you want to permanently delete Order #${orderId}? This cannot be undone.`,
      confirmLabel: "Yes, Delete",
      cancelLabel: "Keep Order",
      variant: "danger",
      onConfirm: async () => {
        try {
          const res = await apiFetch(`/api/v1/orders/${orderId}`, { method: "DELETE" });
          if (!res.ok) throw new Error("Failed to delete order");
          setOrders((prev) => prev.filter((o) => o.id !== orderId));
          if (selectedOrder?.id === orderId) setSelectedOrder(null);
          loadAnalytics(selectedBizId);
          notify(`Order #${orderId} deleted.`, "Order Deleted");
        } catch (err) {
          notifyError(err instanceof Error ? err.message : "Delete failed");
        }
      },
    });
  }

  function handleOpenOrdersExport() {
    if (filteredOrders.length === 0) return;
    setExportDataset({
      title: `${activeBiz?.name || "Store"} — Customer Orders`,
      filenameBase: `whatsflow_orders_biz_${selectedBizId}`,
      sheetName: "Customer Orders",
      rows: filteredOrders,
      columns: [
        { header: "Order ID", accessor: (o: Order) => `#${o.id}`, width: 8 },
        { header: "Customer Name", accessor: (o: Order) => o.customer_name || "Unknown", width: 18 },
        { header: "Phone", accessor: (o: Order) => o.customer_phone, width: 15 },
        { header: "Items", accessor: (o: Order) => o.item_summary, width: 28 },
        { header: "Amount (NGN)", accessor: (o: Order) => o.amount_ngn, width: 12 },
        { header: "Payment Method", accessor: (o: Order) => formatPaymentMethod(o.payment_method), width: 16 },
        { header: "Status", accessor: (o: Order) => o.payment_status, width: 12 },
        { header: "Created At", accessor: (o: Order) => formatDateTime(o.created_at), width: 18 },
      ],
    });
  }

  function buildWhatsAppFollowUpUrl(order: Order): string {
    const digits = order.customer_phone.replace(/\D/g, "");
    const bizName = activeBiz?.name || "our store";
    const text = `Hi ${order.customer_name || "there"}, following up from ${bizName} regarding your Order #${order.id} (${order.item_summary}, ${formatNgn(order.amount_ngn)}). Current status: ${order.payment_status}.`;
    return `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
  }

  const activeBiz = businesses.find((b) => b.id === selectedBizId);
  const isPartnerStore = Boolean(activeBiz?.is_partner_store || activeBiz?.external_store_id || activeBiz?.partner_slug);
  const partnerBrandName = activeBiz?.partner_name || "Business Platform";
  const hasStoreFeature = useCallback(
    (key: string) => {
      if (!activeBiz?.enabled_features) return true;
      return activeBiz.enabled_features[key] !== false;
    },
    [activeBiz]
  );

  const filteredOrders = useMemo(() => {
    const q = orderSearch.trim().toLowerCase();
    return orders.filter((o) => {
      if (orderStatusFilter !== "all" && o.payment_status !== orderStatusFilter) return false;
      if (!q) return true;
      return (
        String(o.id).includes(q) ||
        (o.customer_name || "").toLowerCase().includes(q) ||
        o.customer_phone.toLowerCase().includes(q) ||
        o.item_summary.toLowerCase().includes(q)
      );
    });
  }, [orders, orderSearch, orderStatusFilter]);

  const totalOrderPages = Math.max(1, Math.ceil(filteredOrders.length / orderPageSize));
  const safeOrderPage = Math.min(Math.max(1, orderPage), totalOrderPages);
  useEffect(() => {
    if (orderPage !== safeOrderPage) setOrderPage(safeOrderPage);
  }, [orderPage, safeOrderPage]);

  const paginatedOrders = useMemo(() => {
    const start = (safeOrderPage - 1) * orderPageSize;
    return filteredOrders.slice(start, start + orderPageSize);
  }, [filteredOrders, safeOrderPage, orderPageSize]);

  const filteredStaff = useMemo(() => {
    const q = staffSearch.trim().toLowerCase();
    return staffList.filter((s) => {
      if (staffRoleFilter !== "all" && (s.role || "").toLowerCase() !== staffRoleFilter.toLowerCase()) return false;
      if (!q) return true;
      return (
        (s.full_name || "").toLowerCase().includes(q) ||
        (s.phone || "").toLowerCase().includes(q) ||
        (s.role || "").toLowerCase().includes(q) ||
        (s.branch_name || "").toLowerCase().includes(q)
      );
    });
  }, [staffList, staffSearch, staffRoleFilter]);

  const totalStaffPages = Math.max(1, Math.ceil(filteredStaff.length / staffPageSize));
  const safeStaffPage = Math.min(Math.max(1, staffPage), totalStaffPages);
  useEffect(() => {
    if (staffPage !== safeStaffPage) setStaffPage(safeStaffPage);
  }, [staffPage, safeStaffPage]);

  const paginatedStaff = useMemo(() => {
    const start = (safeStaffPage - 1) * staffPageSize;
    return filteredStaff.slice(start, start + staffPageSize);
  }, [filteredStaff, safeStaffPage, staffPageSize]);

  if (!authChecked) {
    return (
      <div className="relative min-h-screen bg-gray-50 dark:bg-slate-950 overflow-hidden">
        {/* Blurred workspace preview during initial boot */}
        <div
          aria-hidden="true"
          className="filter blur-[4px] opacity-60 pointer-events-none select-none min-h-screen"
        >
          <div className="bg-white dark:bg-slate-900 border-b border-gray-200 dark:border-slate-800 px-6 py-4 flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-xl bg-emerald-600/80" />
              <div className="space-y-1.5">
                <div className="h-4 w-32 rounded bg-slate-200 dark:bg-slate-800" />
                <div className="h-2.5 w-40 rounded bg-slate-100 dark:bg-slate-800/70" />
              </div>
            </div>
            <div className="flex items-center gap-2">
              <div className="h-8 w-44 rounded-xl bg-slate-200 dark:bg-slate-800" />
              <div className="h-8 w-28 rounded-xl bg-emerald-200 dark:bg-emerald-900" />
              <div className="h-9 w-9 rounded-full bg-slate-200 dark:bg-slate-800" />
            </div>
          </div>
          <div className="max-w-6xl mx-auto p-6 space-y-5">
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              {[1, 2, 3, 4].map((n) => (
                <div key={n} className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-2">
                  <div className="h-3 w-20 rounded bg-slate-200 dark:bg-slate-800" />
                  <div className="h-6 w-24 rounded bg-slate-300 dark:bg-slate-700" />
                </div>
              ))}
            </div>
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-6 space-y-3 h-72">
              <div className="h-4 w-48 rounded bg-slate-200 dark:bg-slate-800" />
              <div className="h-12 w-full rounded-xl bg-slate-100 dark:bg-slate-800/70" />
              <div className="h-12 w-3/4 rounded-xl bg-slate-100 dark:bg-slate-800/70" />
            </div>
          </div>
        </div>

        {/* Frosted glass centered status card */}
        <div className="fixed inset-0 flex items-center justify-center p-4 bg-white/40 dark:bg-slate-900/45 backdrop-blur-md">
          <div className="bg-white/95 dark:bg-slate-900/95 backdrop-blur-md border border-gray-200/80 dark:border-slate-700/80 rounded-3xl shadow-2xl px-7 py-6 flex flex-col items-center text-center max-w-xs w-full">
            <Spinner size="lg" className="text-emerald-600 dark:text-emerald-400" />
            <p className="text-sm font-extrabold text-gray-900 dark:text-white mt-3.5">Loading WhatsFlow AI...</p>
            <p className="text-xs text-gray-500 dark:text-slate-300 mt-1">
              Preparing your workspace and syncing store data.
            </p>
          </div>
        </div>
      </div>
    );
  }

  if (authStatus && !authStatus.authenticated) {
    return <LockScreen authStatus={authStatus} onUnlocked={loadBusinesses} />;
  }

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-slate-950 text-gray-900 dark:text-white pb-10 overflow-x-hidden">
      {/* Sticky Top Header */}
      <header className="sticky top-0 z-30 bg-white/95 dark:bg-slate-900/95 backdrop-blur border-b border-gray-200 dark:border-slate-700/80">
        <div className="max-w-6xl mx-auto px-3 sm:px-6 py-3 flex flex-col md:flex-row md:items-center md:justify-between gap-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-9 h-9 rounded-xl bg-emerald-600 text-white flex items-center justify-center font-black text-base shadow-xs shrink-0">
                W
              </div>
              <div className="shrink-0">
                <div className="flex items-center gap-2">
                  <h1 className="text-base sm:text-lg font-extrabold text-gray-900 dark:text-white whitespace-nowrap">WhatsFlow AI</h1>
                  <span className="hidden xl:inline-flex text-[10px] font-bold uppercase tracking-wide bg-emerald-50 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40 px-2 py-0.5 rounded-full whitespace-nowrap">
                    Multi-Tenant
                  </span>
                  {activeBiz?.subscription_plan_name && (
                    <span className="hidden lg:inline-flex text-[10px] font-extrabold bg-indigo-100 dark:bg-indigo-950/60 text-indigo-800 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-700/50 px-2 py-0.5 rounded-full whitespace-nowrap">
                      Plan: {activeBiz.subscription_plan_name}
                    </span>
                  )}
                </div>
                <p className="text-[11px] text-gray-500 dark:text-slate-200 whitespace-nowrap">WhatsApp &amp; Web Chatbox AI Hub</p>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-end gap-1.5 sm:hidden">
              <button
                type="button"
                onClick={toggleTheme}
                aria-label="Toggle dark mode"
                className="p-2 rounded-xl bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-white border border-gray-200 dark:border-slate-700 cursor-pointer"
              >
                {darkMode ? (
                  <svg className="w-4 h-4 text-amber-300" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 3v1m0 16v1m9-9h-1M4 12H3m15.364-6.364l-.707.707M6.343 17.657l-.707.707m12.728 0l-.707-.707M6.343 6.343l-.707-.707M16 12a4 4 0 11-8 0 4 4 0 018 0z" />
                  </svg>
                ) : (
                  <svg className="w-4 h-4 text-emerald-700 dark:text-emerald-300" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z" />
                  </svg>
                )}
              </button>
              {isDemoSandbox ? (
                <button
                  type="button"
                  onClick={() => setShowUnlockModal(true)}
                  className="inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-2 rounded-xl shadow-xs cursor-pointer"
                >
                  Unlock
                </button>
              ) : (
                <>
                  {(authStatus?.is_super_admin || authStatus?.user?.can_create_store) && !authStatus?.user?.has_only_locked_stores && (
                    <a
                      href="/business?register=1"
                      className="inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-2.5 py-2 rounded-xl shadow-xs cursor-pointer whitespace-nowrap"
                    >
                      + Business
                    </a>
                  )}
                  {authStatus?.user ? (
                    <UserProfileMenu
                      fullName={authStatus.user.full_name}
                      email={authStatus.user.email}
                      role={authStatus.user.role}
                      avatarUrl={authStatus.user.avatar_url}
                      isSuperAdmin={Boolean(authStatus?.is_super_admin)}
                      isBusinessOwner={Boolean(authStatus?.is_business_owner)}
                      onOpenAccount={() => setShowAccountModal(true)}
                      onOpenHelp={() => setShowPlatformHelpModal(true)}
                      onSwitchToBusiness={
                        authStatus?.is_business_owner
                          ? () => {
                              confirmAction({
                                title: "Open Business Owner Console?",
                                message: "Switch from your store workspace to the Business Owner Console?",
                                confirmLabel: "Open Business Console",
                                variant: "emerald",
                                onConfirm: () => {
                                  window.location.href = "/business";
                                },
                              });
                            }
                          : undefined
                      }
                      onSwitchToAdmin={
                        authStatus?.is_super_admin
                          ? () => {
                              confirmAction({
                                title: "Open Super Admin Console?",
                                message: "Switch from the store workspace to the Super Admin & Developer Console?",
                                confirmLabel: "Open Admin Console",
                                variant: "emerald",
                                onConfirm: () => {
                                  window.location.href = "/admin";
                                },
                              });
                            }
                          : undefined
                      }
                      onSignOut={() => {
                        confirmAction({
                          title: "Sign Out of WhatsFlow AI?",
                          message: "Are you sure you want to sign out of your account?",
                          confirmLabel: "Yes, Sign Out",
                          variant: "warning",
                          onConfirm: () => {
                            clearOwnerToken();
                            setSelectedBizId(0);
                            setBusinesses([]);
                            if (typeof window !== "undefined" && window.location.search) {
                              window.history.replaceState({}, "", "/");
                            }
                            loadBusinesses();
                            notify("Signed out.", "Signed Out");
                          },
                        });
                      }}
                    />
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => setShowPlatformHelpModal(true)}
                        className="inline-flex items-center gap-1 bg-sky-50 dark:bg-sky-950/50 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 text-xs font-bold px-2.5 py-2 rounded-xl cursor-pointer"
                      >
                        Help
                      </button>
                      {authStatus?.auth_enabled && (
                        <button
                          type="button"
                          onClick={() => {
                            confirmAction({
                              title: "Lock Workspace?",
                              message: "Lock the dashboard and require authentication to unlock again?",
                              confirmLabel: "Yes, Lock",
                              variant: "warning",
                              onConfirm: () => {
                                clearOwnerToken();
                                setSelectedBizId(0);
                                setBusinesses([]);
                                if (typeof window !== "undefined" && window.location.search) {
                                  window.history.replaceState({}, "", "/");
                                }
                                loadBusinesses();
                                notify("Workspace locked.", "Signed Out");
                              },
                            });
                          }}
                          className="inline-flex items-center gap-1 bg-gray-100 dark:bg-slate-800 text-gray-800 dark:text-white border border-gray-200 dark:border-slate-700 text-xs font-semibold px-2.5 py-2 rounded-xl cursor-pointer"
                        >
                          Lock
                        </button>
                      )}
                    </>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 min-w-0 flex-1">
            {isDemoSandbox ? (
              <span className="inline-flex items-center gap-1.5 bg-amber-50 dark:bg-amber-500/20 border border-amber-200 dark:border-amber-500/40 text-amber-800 dark:text-amber-200 rounded-xl px-3 py-2 text-xs font-bold">
                Public Demo Sandbox
              </span>
            ) : (
              <select
                value={selectedBizId}
                onChange={(e) => {
                  const nextId = Number(e.target.value);
                  if (!nextId || nextId === selectedBizId) return;
                  const targetBiz = businesses.find((b) => b.id === nextId);
                  const isTargetStore = Boolean(targetBiz?.is_partner_store || targetBiz?.partner_slug || activeBiz?.is_partner_store || activeBiz?.partner_slug);
                  const noun = isTargetStore ? "Store" : "Business";
                  const currentName = activeBiz?.name || `current ${noun.toLowerCase()}`;
                  const targetName = targetBiz?.name || `${noun} #${nextId}`;
                  confirmAction({
                    title: `Switch ${noun} Workspace?`,
                    message: `Switch active ${noun.toLowerCase()} from "${currentName}" to "${targetName}"?`,
                    confirmLabel: `Switch ${noun}`,
                    variant: "emerald",
                    onConfirm: () => {
                      setSelectedBizId(nextId);
                    },
                  });
                }}
                disabled={loadingBusinesses || businesses.length === 0}
                className="w-full sm:w-auto sm:max-w-[240px] min-w-0 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs sm:text-sm font-semibold text-gray-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-60 truncate"
              >
                {loadingBusinesses ? (
                  <option value={0}>Loading workspaces...</option>
                ) : businesses.length === 0 ? (
                  <option value={0}>No Store or Business Yet</option>
                ) : (
                  businesses.map((b, idx) => {
                    const pLabel = b.partner_name || b.partner_slug;
                    return (
                      <option key={b.id} value={b.id}>
                        #{idx + 1} {b.name} ({pLabel || formatIndustryLabel(b.industry)})
                      </option>
                    );
                  })
                )}
              </select>
            )}
            {!isDemoSandbox && (
              <button
                type="button"
                onClick={() => setShowLinkStoreModal(true)}
                title="Link another store you own (even under a different Gmail) using its 6-digit Store OTP"
                className="px-3 py-2 rounded-xl bg-indigo-50 dark:bg-indigo-950/50 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-700/60 text-xs font-extrabold cursor-pointer whitespace-nowrap shrink-0"
              >
                + Link Store
              </button>
            )}
            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle dark mode"
              title={darkMode ? "Switch to Light Mode" : "Switch to Dark Mode"}
              className="hidden sm:inline-flex p-2.5 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-700 dark:text-white border border-gray-200 dark:border-slate-700 transition cursor-pointer shrink-0"
            >
              {darkMode ? (
                <svg className="w-4 h-4 text-amber-300" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M12 3v1m0 16v1m9-9h-1M4 12H3m15.364-6.364l-.707.707M6.343 17.657l-.707.707m12.728 0l-.707-.707M6.343 6.343l-.707-.707M16 12a4 4 0 11-8 0 4 4 0 018 0z" />
                </svg>
              ) : (
                <svg className="w-4 h-4 text-emerald-700 dark:text-emerald-300" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z" />
                </svg>
              )}
            </button>
            {isDemoSandbox ? (
              <button
                type="button"
                onClick={() => setShowUnlockModal(true)}
                className="hidden sm:inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-semibold px-3.5 py-2 rounded-xl shadow-xs transition cursor-pointer shrink-0"
              >
                Unlock Owner Mode
              </button>
            ) : (
              <>
                {authStatus?.is_business_owner && (
                  <button
                    type="button"
                    onClick={() => {
                      confirmAction({
                        title: "Open Business Owner Console?",
                        message: "Switch from your store workspace to manage your Businesses, Chatbox Branding, APIs & Store Owners?",
                        confirmLabel: "Open Business Console",
                        variant: "emerald",
                        onConfirm: () => {
                          window.location.href = "/business";
                        },
                      });
                    }}
                    className="hidden sm:inline-flex items-center gap-1 bg-sky-50 dark:bg-sky-950/60 hover:bg-sky-100 dark:hover:bg-sky-900/70 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 text-xs font-bold px-3 py-2 rounded-xl transition cursor-pointer shrink-0 whitespace-nowrap"
                  >
                    Business Console
                  </button>
                )}
                {authStatus?.is_super_admin && (
                  <button
                    type="button"
                    onClick={() => {
                      confirmAction({
                        title: "Open Super Admin Console?",
                        message: "Switch from your store workspace to the Platform Super Admin & Developer Console?",
                        confirmLabel: "Open Admin Console",
                        variant: "emerald",
                        onConfirm: () => {
                          window.location.href = "/admin";
                        },
                      });
                    }}
                    className="hidden sm:inline-flex items-center gap-1 bg-indigo-50 dark:bg-indigo-950/60 hover:bg-indigo-100 dark:hover:bg-indigo-900/70 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 text-xs font-bold px-3 py-2 rounded-xl transition cursor-pointer shrink-0 whitespace-nowrap"
                  >
                    Admin Console
                  </button>
                )}
                {(authStatus?.is_super_admin || authStatus?.user?.can_create_store) && !authStatus?.user?.has_only_locked_stores && (
                  <a
                    href="/business?register=1"
                    className="hidden sm:inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-semibold px-3.5 py-2 rounded-xl shadow-xs transition cursor-pointer shrink-0 whitespace-nowrap"
                  >
                    + New Business
                  </a>
                )}
                <button
                  type="button"
                  onClick={() => setShowPlatformHelpModal(true)}
                  title="Help Guide, Support & Developer Credits"
                  className="hidden sm:inline-flex items-center gap-1 bg-sky-50 dark:bg-sky-950/50 hover:bg-sky-100 dark:hover:bg-sky-900/60 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 text-xs font-bold px-3 py-2 rounded-xl transition cursor-pointer shrink-0 whitespace-nowrap"
                >
                  ? Help
                </button>
                {authStatus?.user ? (
                  <div className="hidden sm:flex items-center shrink-0">
                    <UserProfileMenu
                      fullName={authStatus.user.full_name}
                      email={authStatus.user.email}
                      role={authStatus.user.role}
                      avatarUrl={authStatus.user.avatar_url}
                      isSuperAdmin={Boolean(authStatus?.is_super_admin)}
                      isBusinessOwner={Boolean(authStatus?.is_business_owner)}
                      onOpenAccount={() => setShowAccountModal(true)}
                      onOpenHelp={() => setShowPlatformHelpModal(true)}
                      onSwitchToBusiness={
                        authStatus?.is_business_owner
                          ? () => {
                              confirmAction({
                                title: "Open Business Owner Console?",
                                message: "Switch from your store workspace to the Business Owner Console?",
                                confirmLabel: "Open Business Console",
                                variant: "emerald",
                                onConfirm: () => {
                                  window.location.href = "/business";
                                },
                              });
                            }
                          : undefined
                      }
                      onSwitchToAdmin={
                        authStatus?.is_super_admin
                          ? () => {
                              confirmAction({
                                title: "Open Super Admin Console?",
                                message: "Switch from your store workspace to the Platform Super Admin & Developer Console?",
                                confirmLabel: "Open Admin Console",
                                variant: "emerald",
                                onConfirm: () => {
                                  window.location.href = "/admin";
                                },
                              });
                            }
                          : undefined
                      }
                      onSignOut={() => {
                        confirmAction({
                          title: "Sign Out of WhatsFlow AI?",
                          message: "Are you sure you want to sign out of your account?",
                          confirmLabel: "Yes, Sign Out",
                          variant: "warning",
                          onConfirm: () => {
                            clearOwnerToken();
                            setSelectedBizId(0);
                            setBusinesses([]);
                            if (typeof window !== "undefined" && window.location.search) {
                              window.history.replaceState({}, "", "/");
                            }
                            loadBusinesses();
                            notify("Signed out.", "Signed Out");
                          },
                        });
                      }}
                    />
                  </div>
                ) : (
                  authStatus?.auth_enabled && (
                    <button
                      type="button"
                      onClick={() => {
                        confirmAction({
                          title: "Lock Workspace?",
                          message: "Lock the dashboard and require authentication to unlock again?",
                          confirmLabel: "Yes, Lock",
                          variant: "warning",
                          onConfirm: () => {
                            clearOwnerToken();
                            loadBusinesses();
                            notify("Workspace locked.", "Signed Out");
                          },
                        });
                      }}
                      className="hidden sm:inline-flex items-center gap-1 bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white border border-gray-200 dark:border-slate-700 text-xs font-semibold px-3 py-2 rounded-xl transition cursor-pointer shrink-0"
                    >
                      Lock
                    </button>
                  )
                )}
              </>
            )}
          </div>
        </div>

        {/* Responsive Navigation Tabs */}
        <div className="max-w-6xl mx-auto px-3 sm:px-6 border-t border-gray-100 dark:border-slate-800">
          <nav className="grid grid-cols-2 sm:flex sm:items-center gap-1.5 sm:gap-2 py-2">
            {[
              {
                id: "chat" as TabId,
                mobileLabel: "Inbox",
                label: "WhatsApp Inbox",
                count: conversations.length,
                loading: !isDemoSandbox && (loadingBusinesses || loadingConversations),
                hasCount: true,
              },
              ...(LIVE_VOICE_AI_ENABLED
                ? [
                    {
                      id: "voice" as TabId,
                      mobileLabel: "Voice AI",
                      label: "Voice AI & Calls",
                      count: voiceCallCount,
                      loading: false,
                      hasCount: voiceCallCount > 0,
                    },
                  ]
                : []),
              {
                id: "orders" as TabId,
                mobileLabel: "Orders",
                label: "Orders",
                count: orders.length,
                loading: !isDemoSandbox && (loadingBusinesses || loadingOrders),
                hasCount: true,
              },
              {
                id: "catalog" as TabId,
                mobileLabel: "Catalog",
                label: "Catalog",
                count: catalogSources.length,
                loading: !isDemoSandbox && (loadingBusinesses || loadingCatalog),
                hasCount: true,
              },
              {
                id: "staff" as TabId,
                mobileLabel: "Staff",
                label: "Staff & Roles",
                count: staffList.length,
                loading: !isDemoSandbox && (loadingBusinesses || loadingStaff),
                hasCount: true,
              },
              {
                id: "messages" as TabId,
                mobileLabel: "Logs",
                label: "Message Log",
                count: 0,
                loading: false,
                hasCount: false,
              },
              {
                id: "connect" as TabId,
                mobileLabel: "Business Settings",
                label: isPartnerStore ? "Store & AI Settings" : "Business & AI Settings",
                count: 0,
                loading: !isDemoSandbox && (loadingBusinesses || syncingBusiness),
                hasCount: false,
              },
            ].map((tab) => {
              const isActive = activeTab === tab.id;
              const spinner = (
                <span
                  aria-label="Loading"
                  className={`inline-block w-3 h-3 rounded-full border-2 border-t-transparent animate-spin align-middle ${
                    isActive ? "border-white" : "border-emerald-600 dark:border-emerald-400"
                  }`}
                />
              );
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    if (tab.id === "staff" && !isDemoSandbox && activeBiz?.has_staff_pin && !staffTabUnlocked) {
                      setPinPromptValue("");
                      setPinPrompt({
                        pinType: "staff",
                        title: "Staff & Security PIN",
                        subtitle: "Enter your Staff Management PIN to view, add, or edit staff & roles.",
                        onVerified: () => {
                          setStaffTabUnlocked(true);
                          setActiveTab("staff");
                        },
                      });
                      return;
                    }
                    setActiveTab(tab.id);
                  }}
                  className={`px-3 py-1.5 rounded-xl text-xs sm:text-sm font-semibold transition cursor-pointer text-center truncate inline-flex items-center justify-center gap-1.5 ${
                    isActive
                      ? "bg-emerald-600 text-white shadow-xs"
                      : "text-gray-600 dark:text-slate-100 bg-gray-50 sm:bg-transparent dark:bg-slate-800/60 sm:dark:bg-transparent hover:bg-gray-100 dark:hover:bg-slate-800 hover:text-gray-900 dark:hover:text-white"
                  }`}
                >
                  <span className="sm:hidden">{tab.mobileLabel}</span>
                  <span className="hidden sm:inline">{tab.label}</span>
                  {tab.hasCount ? (
                    <span className="inline-flex items-center">
                      ({tab.loading ? spinner : tab.count})
                    </span>
                  ) : (
                    tab.loading && spinner
                  )}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-3 sm:px-6 pt-4 sm:pt-6 space-y-5">
        {activeBiz?.admin_support_view && (
          <div className="rounded-2xl border border-indigo-300 dark:border-indigo-700 bg-indigo-50 dark:bg-indigo-950/40 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-indigo-950 dark:text-indigo-100">
              <span className="font-extrabold">Super Admin Support View:</span> You are inspecting{" "}
              <span className="font-bold">{activeBiz.name}</span>
              {activeBiz.store_code ? ` (#${activeBiz.store_code})` : ""}.
            </div>
            <a
              href="/admin"
              className="px-3 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold whitespace-nowrap"
            >
              Back to Super Admin
            </a>
          </div>
        )}
        {/* KPI Cards Strip (Owner Mode only) */}
        {!isDemoSandbox && (
        <section className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          {(() => {
            const kpiLoading = loadingBusinesses || syncingBusiness || loadingAnalytics;
            return (
              <>
                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-3.5 sm:p-4 shadow-2xs">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-slate-200">Paid Revenue</p>
                  {kpiLoading ? (
                    <div className="mt-2 space-y-2">
                      <div className="h-6 w-24 rounded-lg wf-shimmer" />
                      <div className="h-3 w-20 rounded wf-shimmer" />
                    </div>
                  ) : (
                    <>
                      <p className="text-lg sm:text-xl font-black text-emerald-700 dark:text-emerald-300 mt-1 truncate">
                        {formatNgn(analytics?.paid_revenue ?? 0)}
                      </p>
                      <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-0.5">{analytics?.completed_orders ?? 0} paid / fulfilled</p>
                    </>
                  )}
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-3.5 sm:p-4 shadow-2xs">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-slate-200">Pending Pipeline</p>
                  {kpiLoading ? (
                    <div className="mt-2 space-y-2">
                      <div className="h-6 w-24 rounded-lg wf-shimmer" />
                      <div className="h-3 w-20 rounded wf-shimmer" />
                    </div>
                  ) : (
                    <>
                      <p className="text-lg sm:text-xl font-black text-amber-600 dark:text-amber-300 mt-1 truncate">
                        {formatNgn(analytics?.pending_revenue ?? 0)}
                      </p>
                      <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-0.5">{analytics?.pending_orders ?? 0} awaiting payment</p>
                    </>
                  )}
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-3.5 sm:p-4 shadow-2xs">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-slate-200">Chat Conversion</p>
                  {kpiLoading ? (
                    <div className="mt-2 space-y-2">
                      <div className="h-6 w-16 rounded-lg wf-shimmer" />
                      <div className="h-3 w-24 rounded wf-shimmer" />
                    </div>
                  ) : (
                    <>
                      <p className="text-lg sm:text-xl font-black text-gray-900 dark:text-white mt-1">{analytics?.conversion_rate ?? 0}%</p>
                      <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-0.5">
                        {analytics?.unique_customers ?? 0} unique customer(s)
                      </p>
                    </>
                  )}
                </div>

                <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-3.5 sm:p-4 shadow-2xs">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-slate-200">AI Messages &amp; Docs</p>
                  {kpiLoading ? (
                    <div className="mt-2 space-y-2">
                      <div className="h-6 w-16 rounded-lg wf-shimmer" />
                      <div className="h-3 w-28 rounded wf-shimmer" />
                    </div>
                  ) : (
                    <>
                      <p className="text-lg sm:text-xl font-black text-gray-900 dark:text-white mt-1">{analytics?.total_messages ?? 0}</p>
                      <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-0.5">
                        {analytics?.catalog_sources ?? 0} catalog source(s) indexed
                      </p>
                    </>
                  )}
                </div>
              </>
            );
          })()}
        </section>
        )}

        {/* PUBLIC DEMO SANDBOX BANNER */}
        {isDemoSandbox && activeTab === "chat" && (
          <div className="bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-500/40 rounded-2xl p-3.5 sm:p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="text-xs sm:text-sm font-bold text-amber-950 dark:text-white">
                Public Demo Sandbox (UrbanTech Store)
              </p>
              <p className="text-[11px] sm:text-xs text-amber-900 dark:text-amber-200 mt-0.5 leading-relaxed">
                Ask about Wireless Earbuds Pro (NGN 85,000), Power Bank (NGN 35,000), or Smartwatch (NGN 120,000). Real stores, orders, and webhooks are safely locked.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <select
                value={settingsTone}
                onChange={(e) => setSettingsTone(e.target.value as AiTone)}
                aria-label="Demo AI Tone"
                className="bg-white dark:bg-slate-800 border border-amber-300 dark:border-amber-500/40 text-gray-900 dark:text-white rounded-xl px-2.5 py-2 text-xs font-semibold"
              >
                <option value="playful">Funny &amp; Playful</option>
                <option value="informal">Casual &amp; Informal</option>
                <option value="friendly_lagos">Warm &amp; Friendly (Default)</option>
                <option value="concise">Short &amp; Concise</option>
                <option value="luxury">Luxury Concierge</option>
                <option value="formal">Formal / Corporate</option>
              </select>
              <button
                type="button"
                onClick={() => setShowUnlockModal(true)}
                className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
              >
                Unlock Owner Mode
              </button>
            </div>
          </div>
        )}

        {/* EMPTY / DOWNGRADED WORKSPACE */}
        {!isDemoSandbox && authChecked && !loadingBusinesses && authStatus?.authenticated && businesses.length === 0 ? (
          authStatus?.user?.has_only_locked_stores ? (
            <section className="bg-white dark:bg-slate-900 rounded-2xl border border-amber-300 dark:border-amber-500/40 p-6 sm:p-10 text-center space-y-4 shadow-2xs max-w-xl mx-auto">
              <div className="w-12 h-12 rounded-2xl bg-amber-500 text-white flex items-center justify-center font-black text-xl mx-auto shadow-xs">
                !
              </div>
              <h2 className="text-lg sm:text-xl font-extrabold text-gray-900 dark:text-white">
                Plan Upgrade Required on {authStatus?.user?.upgrade_required_business || "Your Business App"}
              </h2>
              <p className="text-xs sm:text-sm text-gray-600 dark:text-slate-200 leading-relaxed">
                None of your active stores currently include WhatsFlow AI access (or your plan was downgraded). Upgrade your store plan inside{" "}
                <strong>{authStatus?.user?.upgrade_required_business || "your platform"}</strong> to unlock WhatsFlow AI again.
              </p>
              <div className="flex flex-wrap items-center justify-center gap-2.5">
                {authStatus?.is_business_owner && (
                  <a
                    href="/business"
                    className="inline-flex items-center justify-center bg-sky-600 hover:bg-sky-700 text-white text-sm font-bold px-5 py-2.5 rounded-xl shadow-xs cursor-pointer"
                  >
                    Open Business Owner Console
                  </a>
                )}
                <button
                  type="button"
                  onClick={() => {
                    clearOwnerToken();
                    setSelectedBizId(0);
                    setBusinesses([]);
                    void loadBusinesses();
                  }}
                  className="inline-flex items-center justify-center bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 text-white text-sm font-bold px-5 py-2.5 rounded-xl cursor-pointer"
                >
                  Sign Out
                </button>
              </div>
            </section>
          ) : (
            <section className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-6 sm:p-10 text-center space-y-4 shadow-2xs max-w-xl mx-auto">
              <div className="w-12 h-12 rounded-2xl bg-emerald-600 text-white flex items-center justify-center font-black text-xl mx-auto shadow-xs">
                W
              </div>
              <h2 className="text-lg sm:text-xl font-extrabold text-gray-900 dark:text-white">
                Register Your First Business
              </h2>
              <p className="text-xs sm:text-sm text-gray-600 dark:text-slate-200 leading-relaxed">
                Your account is verified and approved. Register your Business on WhatsFlow first to connect your store database APIs, manage stores under your Business, and launch your AI assistant.
              </p>
              <div className="flex flex-wrap items-center justify-center gap-2.5">
                <a
                  href="/business?register=1"
                  className="inline-flex items-center justify-center bg-sky-600 hover:bg-sky-700 text-white text-sm font-bold px-5 py-2.5 rounded-xl shadow-xs cursor-pointer"
                >
                  + Register Business
                </a>
                {authStatus?.user && (
                  <button
                    type="button"
                    onClick={() => setShowAccountModal(true)}
                    className="inline-flex items-center justify-center bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white text-sm font-bold px-4 py-2.5 rounded-xl border border-gray-200 dark:border-slate-700 cursor-pointer"
                  >
                    Account &amp; Email Alerts
                  </button>
                )}
              </div>
            </section>
          )
        ) : (
        <>
        {activeBiz?.status === "pending_approval" && (
          <div className="bg-amber-50 dark:bg-amber-950/40 border border-amber-300 dark:border-amber-500/40 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-extrabold bg-amber-200/80 dark:bg-amber-500/20 text-amber-900 dark:text-amber-200 border border-amber-300 dark:border-amber-500/40">
                  Pending Admin Approval
                </span>
                <span className="text-xs font-mono text-amber-900/80 dark:text-amber-200/80">
                  #{activeBiz.store_code}
                </span>
              </div>
              <p className="text-xs text-amber-950 dark:text-amber-100 leading-relaxed">
                <strong>{activeBiz.name}</strong> is saved and you can configure your AI, catalog, APIs, and staff now. Customer-facing AI replies will activate as soon as Super Admin approves it.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={escalatingApproval || Boolean(activeBiz.approval_escalated)}
                onClick={() => void handleEscalateApproval()}
                className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-amber-600 hover:bg-amber-700 text-white disabled:opacity-60 cursor-pointer shadow-xs"
              >
                {activeBiz.approval_escalated
                  ? "Escalated to Admin"
                  : escalatingApproval
                  ? "Notifying..."
                  : "Escalate to Admin (Fast Review)"}
              </button>
              {authStatus?.admin_whatsapp_number && (
                <a
                  href={`https://wa.me/${authStatus.admin_whatsapp_number.replace(/\D/g, "")}?text=${encodeURIComponent(
                    `Hello Admin, please approve my business "${activeBiz.name}" (#${activeBiz.store_code}) on WhatsFlow AI.`
                  )}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white shadow-xs"
                >
                  Message Admin on WhatsApp
                </a>
              )}
            </div>
          </div>
        )}
        {activeBiz?.status === "suspended" && (
          <div className="bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-500/40 rounded-2xl p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs text-rose-900 dark:text-rose-200">
            <span>
              <strong>Workspace Paused:</strong> This business is currently paused or suspended. Request assistance if you need Super Admin review.
            </span>
            <button
              type="button"
              onClick={() => setShowHelpModal(true)}
              className="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white font-bold cursor-pointer"
            >
              Contact Admin
            </button>
          </div>
        )}
        {/* TAB 1: WHATSAPP INBOX & SIMULATOR */}
        {activeTab === "chat" && (
          <section className="w-full min-w-0 bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 shadow-xs overflow-hidden">
            {!isDemoSandbox && (loadingBusinesses || loadingConversations) && (
              <div className="px-4 py-2 bg-emerald-50/90 dark:bg-emerald-950/50 border-b border-emerald-200 dark:border-emerald-500/30 flex items-center gap-2 text-xs font-semibold text-emerald-800 dark:text-emerald-200">
                <span className="w-3.5 h-3.5 rounded-full border-2 border-emerald-600 border-t-transparent animate-spin shrink-0" />
                <span>Fetching WhatsApp threads for {activeBiz?.name || "your store"}...</span>
              </div>
            )}
            {!isDemoSandbox && escalations.length > 0 && (
              <div className="px-4 py-3 bg-amber-50/90 dark:bg-amber-950/35 border-b border-amber-200 dark:border-amber-500/30 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold uppercase tracking-wide text-amber-800 dark:text-amber-200">
                    Customer Follow-Ups Needed ({escalations.length})
                  </span>
                  {escalations.length > 4 && (
                    <button
                      type="button"
                      onClick={() => setShowAllEscalations((v) => !v)}
                      className="text-[11px] font-bold text-amber-800 dark:text-amber-200 hover:underline cursor-pointer"
                    >
                      {showAllEscalations ? "Show fewer" : `Show all (${escalations.length})`}
                    </button>
                  )}
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {(showAllEscalations ? escalations : escalations.slice(0, 4)).map((esc) => (
                    <div
                      key={esc.id}
                      className="rounded-xl bg-white dark:bg-slate-900 border border-amber-200/80 dark:border-amber-500/30 p-2.5 flex flex-col gap-1.5 shadow-2xs"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-bold text-gray-900 dark:text-slate-100 truncate">
                          {esc.customer_phone}
                        </span>
                        <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200 shrink-0">
                          {esc.stage_label || esc.stage}
                        </span>
                      </div>
                      {esc.question && (
                        <p className="text-xs text-gray-800 dark:text-slate-200 line-clamp-2">
                          <span className="font-semibold">Question:</span> {esc.question}
                        </p>
                      )}
                      {esc.summary && esc.summary !== esc.question && (
                        <p className="text-[11px] text-gray-500 dark:text-slate-400 line-clamp-1">
                          {esc.summary}
                        </p>
                      )}
                      <div className="flex flex-wrap items-center gap-2 pt-0.5">
                        <button
                          type="button"
                          onClick={() => handleSelectConversation(esc.customer_phone)}
                          className="text-[11px] font-semibold px-2.5 py-1 rounded-lg bg-emerald-600 text-white hover:bg-emerald-700 transition cursor-pointer"
                        >
                          Open Chat
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setLearnModal({
                              id: esc.id,
                              question: esc.question || "",
                              answer: "",
                            })
                          }
                          className="text-[11px] font-semibold px-2.5 py-1 rounded-lg bg-sky-600 text-white hover:bg-sky-700 transition cursor-pointer"
                        >
                          Add Answer to AI
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleResolveEscalation(esc.id)}
                          className="text-[11px] font-semibold px-2.5 py-1 rounded-lg border border-gray-200 dark:border-slate-700 text-gray-700 dark:text-slate-300 hover:bg-gray-100 dark:hover:bg-slate-800 transition cursor-pointer"
                        >
                          Mark Followed Up
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
            <div className="grid md:grid-cols-12 min-h-[520px] min-w-0">
              {/* Conversations Sidebar (Owner Mode only) */}
              {!isDemoSandbox && (
              <aside
                className={`${
                  mobileShowList ? "flex" : "hidden"
                } md:flex md:col-span-4 min-w-0 w-full border-b md:border-b-0 md:border-r border-gray-200 dark:border-slate-700/80 bg-white dark:bg-slate-900 flex-col overflow-hidden`}
              >
                <div className="p-3 border-b border-gray-200 dark:border-slate-700/80 bg-gray-50 dark:bg-slate-800/80 space-y-2 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-xs font-bold uppercase tracking-wider text-gray-700 dark:text-slate-200">
                      Customer Threads
                    </h2>
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        disabled={loadingConversations}
                        onClick={() => {
                          loadConversations(selectedBizId);
                          if (customerPhone) loadMessages(selectedBizId, customerPhone);
                        }}
                        className="inline-flex items-center gap-1 text-[11px] font-semibold text-gray-600 dark:text-slate-200 hover:text-emerald-700 dark:hover:text-emerald-300 disabled:opacity-50 cursor-pointer"
                        title="Refresh incoming WhatsApp threads"
                      >
                        {loadingConversations && (
                          <span className="w-2.5 h-2.5 rounded-full border-2 border-emerald-600 border-t-transparent animate-spin" />
                        )}
                        {loadingConversations ? "Refreshing..." : "Refresh"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setMobileShowList(false)}
                        className="md:hidden text-xs font-semibold text-emerald-700 dark:text-emerald-300 cursor-pointer"
                      >
                        Back to Chat
                      </button>
                    </div>
                  </div>
                  <div className="relative">
                    <svg
                      className="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={2}
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M21 21l-4.35-4.35m0 0A7.5 7.5 0 103.5 10.5a7.5 7.5 0 0013.15 6.15z"
                      />
                    </svg>
                    <input
                      value={chatSearch}
                      onChange={(e) => setChatSearch(e.target.value)}
                      placeholder="Search name, phone, or message..."
                      className="w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl pl-8 pr-7 py-1.5 text-xs text-gray-800 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-emerald-500/40 focus:border-emerald-500 transition"
                    />
                    {chatSearch && (
                      <button
                        type="button"
                        onClick={() => setChatSearch("")}
                        className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 dark:text-slate-100 text-xs font-bold cursor-pointer"
                        title="Clear search"
                      >
                        &times;
                      </button>
                    )}
                  </div>
                  <form onSubmit={handleStartNewPhone} className="flex items-center gap-1.5 min-w-0 w-full">
                    <select
                      value={newPhoneCountryCode}
                      onChange={(e) => setNewPhoneCountryCode(e.target.value)}
                      aria-label="Country dial code"
                      className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 text-gray-800 dark:text-white rounded-xl px-2 py-1.5 text-[11px] font-semibold focus:outline-none focus:ring-2 focus:ring-emerald-500/40 shrink-0"
                    >
                      {COUNTRY_DIAL_CODES.map((c) => (
                        <option key={c.label} value={c.code}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                    <input
                      value={newPhoneInput}
                      onChange={(e) => setNewPhoneInput(e.target.value)}
                      placeholder={newPhoneCountryCode ? "Phone number (e.g. 800 000 0000)" : "Full number (e.g. +2348000000000)"}
                      className="flex-1 min-w-0 w-full bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500/40 focus:border-emerald-500 transition"
                    />
                    <button
                      type="submit"
                      className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-1.5 rounded-xl cursor-pointer shrink-0"
                    >
                      Open
                    </button>
                  </form>
                </div>

                <div className="divide-y divide-gray-100 dark:divide-slate-800 max-h-[450px] overflow-y-auto">
                  {(() => {
                    const q = chatSearch.trim().toLowerCase();
                    const filteredConvs = q
                      ? conversations.filter(
                          (c) =>
                            c.customer_phone.toLowerCase().includes(q) ||
                            (c.customer_name || "").toLowerCase().includes(q) ||
                            c.last_message.toLowerCase().includes(q)
                        )
                      : conversations;
                    if (loadingConversations && conversations.length === 0) {
                      return (
                        <div className="p-3.5 space-y-3">
                          {[1, 2, 3, 4].map((row) => (
                            <div key={row} className="flex items-center gap-3">
                              <div className="w-9 h-9 rounded-full wf-shimmer shrink-0" />
                              <div className="flex-1 space-y-1.5">
                                <div className="h-3 w-28 rounded wf-shimmer" />
                                <div className="h-2.5 w-40 rounded wf-shimmer" />
                              </div>
                            </div>
                          ))}
                        </div>
                      );
                    }
                    if (filteredConvs.length === 0) {
                      return (
                        <p className="p-5 text-center text-xs text-gray-400">
                          {conversations.length === 0
                            ? "No conversations yet. Send a message on the right to start."
                            : "No matching customer threads found."}
                        </p>
                      );
                    }
                    return filteredConvs.map((c) => {
                      const active = c.customer_phone === customerPhone;
                      return (
                        <div
                          key={c.customer_phone}
                          onClick={() => handleSelectConversation(c.customer_phone)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") handleSelectConversation(c.customer_phone);
                          }}
                          className={`w-full min-w-0 overflow-hidden text-left p-3 transition cursor-pointer ${
                            active ? "bg-emerald-50/90 dark:bg-emerald-500/20 border-l-4 border-emerald-600 dark:border-emerald-400" : "hover:bg-gray-50 dark:hover:bg-slate-800/70"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2 min-w-0">
                            <span className="font-bold text-xs text-gray-900 dark:text-white truncate min-w-0 flex-1">
                              {c.customer_name || c.customer_phone}
                            </span>
                            <span className="text-[10px] text-gray-400 shrink-0">
                              {formatChatTime(c.last_message_at)}
                            </span>
                          </div>
                          {c.customer_name && (
                            <p className="text-[10px] font-mono text-gray-500 dark:text-slate-200 truncate">{c.customer_phone}</p>
                          )}
                          <p className="text-xs text-gray-600 dark:text-slate-100 truncate mt-1">{c.last_message}</p>
                          <div className="flex items-center justify-between gap-2 mt-1.5 min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap min-w-0">
                              <span className="text-[10px] bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 px-1.5 py-0.5 rounded font-medium">
                                {c.message_count} msgs
                              </span>
                              {c.order_count > 0 && (
                                <span className="text-[10px] bg-emerald-100 dark:bg-emerald-500/25 text-emerald-700 dark:text-emerald-200 px-1.5 py-0.5 rounded font-semibold">
                                  {c.order_count} order(s)
                                </span>
                              )}
                              {c.ai_paused && (
                                <span className="text-[10px] bg-amber-100 dark:bg-amber-500/25 text-amber-800 dark:text-amber-200 px-1.5 py-0.5 rounded font-semibold">
                                  AI Paused
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-3 sm:gap-2 shrink-0">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setRenameModal({ phone: c.customer_phone, name: c.customer_name || "" });
                                }}
                                title="Edit contact name"
                                aria-label="Edit contact name"
                                className="bg-gray-100/80 dark:bg-slate-800 text-gray-600 dark:text-slate-200 hover:text-emerald-600 dark:hover:text-emerald-300 p-2 sm:p-1.5 rounded-lg hover:bg-emerald-50 dark:hover:bg-emerald-500/15 transition cursor-pointer shrink-0"
                              >
                                <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931z" />
                                </svg>
                              </button>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleDeleteThread(c.customer_phone);
                                }}
                                title="Delete chat thread"
                                aria-label="Delete chat thread"
                                className="bg-rose-50 dark:bg-rose-500/15 text-rose-500 hover:text-rose-700 dark:text-rose-400 dark:hover:text-rose-300 p-2 sm:p-1.5 rounded-lg hover:bg-rose-100 dark:hover:bg-rose-500/25 transition cursor-pointer shrink-0"
                              >
                                <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                                </svg>
                              </button>
                            </div>
                          </div>
                        </div>
                      );
                    });
                  })()}
                </div>
              </aside>
              )}

              {/* Main WhatsApp Chat Pane */}
              <div className={`${mobileShowList ? "hidden md:flex" : "flex"} ${isDemoSandbox ? "md:col-span-12" : "md:col-span-8"} min-w-0 w-full flex-col`}>
                {/* WhatsApp Top Bar */}
                <div className="bg-[#075E54] text-white px-3 sm:px-4 py-3 flex flex-wrap sm:flex-nowrap items-center justify-between gap-2 min-w-0">
                  <div className="flex items-center gap-2 min-w-0 flex-1">
                    {!isDemoSandbox && (
                      <button
                        type="button"
                        onClick={() => setMobileShowList(true)}
                        className="md:hidden bg-white/15 hover:bg-white/25 px-2.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer shrink-0"
                      >
                        Chats ({conversations.length})
                      </button>
                    )}
                    <div className="w-9 h-9 rounded-full bg-emerald-400/25 border border-white/30 flex items-center justify-center font-bold text-sm shrink-0">
                      {isDemoSandbox ? "U" : (activeBiz?.name || "W").charAt(0).toUpperCase()}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="font-bold text-sm truncate flex items-center gap-1.5">
                        <span className="truncate">
                          {isDemoSandbox
                            ? "UrbanTech Store (Demo)"
                            : activeBiz?.name || (loadingBusinesses ? "Loading store..." : "WhatsFlow Business")}
                        </span>
                        {!isDemoSandbox && liveSseConnected && (
                          <span
                            title="Real-time WhatsApp updates connected"
                            className="inline-flex items-center gap-1 text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-emerald-400/20 text-emerald-100 border border-emerald-300/30 shrink-0"
                          >
                            <span className="w-1.5 h-1.5 rounded-full bg-emerald-300 animate-pulse" />
                            Live
                          </span>
                        )}
                      </p>
                      <p className="text-[11px] text-emerald-100 truncate font-mono">
                        {isDemoSandbox
                          ? "Interactive Demo (15 msgs/hr limit)"
                          : customerPhone
                          ? `Chatting with ${customerPhone}`
                          : "Select or start a customer chat"}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0 w-full sm:w-auto justify-end">
                    {!isDemoSandbox && (() => {
                      const activeConv = conversations.find((c) => c.customer_phone === customerPhone);
                      const paused = Boolean(activeConv?.ai_paused);
                      const hasLoadedThread = Boolean(activeConv) || messages.length > 0;
                      return (
                        <button
                          type="button"
                          disabled={!hasLoadedThread || loadingMessages}
                          onClick={() => handleToggleAiPause(customerPhone, !paused)}
                          className={`text-[11px] px-2.5 py-1.5 rounded-lg font-semibold cursor-pointer shrink-0 transition disabled:opacity-40 disabled:cursor-not-allowed ${
                            paused
                              ? "bg-amber-400 text-slate-950 hover:bg-amber-300"
                              : "bg-white/15 hover:bg-white/25 text-white"
                          }`}
                          title={
                            !hasLoadedThread
                              ? "Select or start a chat thread first"
                              : paused
                              ? "AI is paused for this chat. Click to resume."
                              : "Pause AI so you can handle this chat manually"
                          }
                        >
                          {paused ? "Resume AI" : "Pause AI"}
                        </button>
                      );
                    })()}
                    {!isDemoSandbox && (
                      <button
                        type="button"
                        disabled={!hasStoreFeature("feature_data_exports") || messages.length === 0}
                        onClick={() => {
                          if (!messages.length || !hasStoreFeature("feature_data_exports")) return;
                          setExportDataset({
                            title: `Chat Transcript — ${customerPhone || "Customer"}`,
                            subtitle: activeBiz?.name || "WhatsFlow Store",
                            filenameBase: `whatsflow_chat_${(customerPhone || "thread").replace(/\W+/g, "_")}`,
                            sheetName: "Chat Transcript",
                            rows: messages,
                            columns: [
                              { header: "Role", accessor: (m: ChatMessage) => m.role === "user" ? "Customer" : "AI / Staff", width: 12 },
                              { header: "Message", accessor: (m: ChatMessage) => m.content, width: 42 },
                              { header: "Attachment", accessor: (m: ChatMessage) => m.media_url || m.media_name || "", width: 22 },
                              { header: "Timestamp", accessor: (m: ChatMessage) => m.created_at ? formatDateTime(m.created_at) : "", width: 18 },
                            ],
                          });
                        }}
                        className="text-[11px] bg-white/15 hover:bg-white/25 text-white px-2.5 py-1.5 rounded-lg font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed shrink-0 transition"
                        title={!hasStoreFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to export chat transcripts" : "Export this customer conversation"}
                      >
                        {hasStoreFeature("feature_data_exports") ? "Export Chat" : "Export (Locked)"}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={clearingChat || (!isDemoSandbox && messages.length === 0)}
                      onClick={handleClearChat}
                      className="text-[11px] bg-amber-500/90 hover:bg-amber-500 text-slate-950 border border-amber-300/60 px-2.5 py-1.5 rounded-lg font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed shrink-0 transition"
                      title="Clear this customer's messages"
                    >
                      {clearingChat ? "Clearing..." : "Reset Chat"}
                    </button>
                  </div>
                </div>

                {!isDemoSandbox && customerPhone && (() => {
                  const latestOrder = orders.find(
                    (o) => o.customer_phone === customerPhone && o.payment_status !== "cancelled"
                  );
                  if (!latestOrder) return null;
                  return (
                    <div className="px-3 sm:px-4 py-2 bg-emerald-50/95 dark:bg-slate-800/95 border-b border-emerald-200 dark:border-slate-700 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="min-w-0 flex-1 flex flex-wrap items-center gap-1.5">
                        <span className="font-extrabold text-emerald-900 dark:text-emerald-200">
                          Order #{latestOrder.id}
                        </span>
                        <span className="text-gray-700 dark:text-slate-200 truncate max-w-[200px] sm:max-w-xs">
                          {latestOrder.item_summary}
                        </span>
                        <span className="font-bold text-gray-900 dark:text-white">
                          ({formatNgn(latestOrder.amount_ngn)})
                        </span>
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full uppercase ${
                            latestOrder.payment_status === "paid" || latestOrder.payment_status === "fulfilled"
                              ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200"
                              : "bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200"
                          }`}
                        >
                          {latestOrder.payment_status}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {latestOrder.payment_status === "pending" && (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleStatusChange(latestOrder.id, "paid")}
                              className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
                            >
                              Mark Paid
                            </button>
                            <button
                              type="button"
                              onClick={() => handleRemindOrder(latestOrder)}
                              className="px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-amber-500 hover:bg-amber-600 text-slate-950 cursor-pointer"
                            >
                              Remind
                            </button>
                          </>
                        )}
                        {latestOrder.payment_status === "paid" && (
                          <button
                            type="button"
                            onClick={() => void handleStatusChange(latestOrder.id, "fulfilled")}
                            className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-sky-600 hover:bg-sky-700 text-white cursor-pointer"
                          >
                            Mark Fulfilled
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })()}

                {/* WhatsApp Chat Canvas */}
                <div className="relative flex-1 min-w-0">
                <div
                  ref={chatContainerRef}
                  onScroll={() => {
                    const c = chatContainerRef.current;
                    if (!c) return;
                    const dist = c.scrollHeight - c.scrollTop - c.clientHeight;
                    setShowScrollBottom(dist > 140);
                  }}
                  className="p-3 sm:p-5 h-[52dvh] min-h-[300px] sm:h-[520px] max-h-[600px] overflow-y-auto space-y-2.5 bg-[#EFEAE2] dark:bg-[#0B141A]"
                >
                  {loadingMessages ? (
                    <div className="h-full flex flex-col items-center justify-center text-center px-4">
                      <div className="bg-white/95 dark:bg-slate-900/95 border border-gray-200 dark:border-slate-700 rounded-2xl px-5 py-3.5 shadow-2xs flex items-center gap-2.5">
                        <span className="w-4 h-4 rounded-full border-2 border-emerald-600 border-t-transparent animate-spin" />
                        <span className="text-xs font-semibold text-gray-800 dark:text-white">
                          Loading messages for {customerPhone}...
                        </span>
                      </div>
                    </div>
                  ) : messages.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center text-center px-4">
                      <div className="bg-white/90 dark:bg-slate-900/95 border border-gray-200 dark:border-slate-700 rounded-2xl px-4 py-3 shadow-2xs max-w-sm">
                        <p className="text-xs font-semibold text-gray-800 dark:text-white">
                          {isDemoSandbox
                            ? "Try the UrbanTech Demo Store"
                            : customerPhone
                            ? `No messages yet with ${customerPhone}`
                            : "No customer chat selected"}
                        </p>
                        <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-1">
                          {isDemoSandbox
                            ? 'Try asking: "How much are Wireless Earbuds Pro and local delivery?"'
                            : customerPhone
                            ? "Send a test message below or wait for this customer to message your WhatsApp number."
                            : 'Select a customer thread on the left, or enter a phone number in "Start new chat (+234...)".'}
                        </p>
                      </div>
                    </div>
                  ) : (
                    messages.map((m, i) => (
                      <div
                        key={m.id ?? `${m.role}-${m.created_at ?? ""}-${i}`}
                        className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}
                      >
                        <div
                          className={`max-w-[88%] sm:max-w-[78%] rounded-2xl px-3.5 py-2 text-xs sm:text-sm shadow-2xs whitespace-pre-wrap ${
                            m.role === "user"
                              ? "bg-[#D9FDD3] dark:bg-[#005C4B] text-gray-900 dark:text-white rounded-br-xs"
                              : "bg-white dark:bg-[#202C33] text-gray-900 dark:text-white rounded-bl-xs border border-gray-200/70 dark:border-slate-700"
                          }`}
                        >
                          {/^\[Voice Note\]:/i.test(m.content) ? (() => {
                            const transcriptKey = String(m.id ?? `${i}-${m.created_at ?? ""}`);
                            const isExpanded = Boolean(expandedTranscripts[transcriptKey]);
                            const transcriptText = m.content.replace(/^\[Voice Note\]:\s*/i, "").trim();
                            const hasPlayableAudio = Boolean(
                              m.has_audio || m.local_audio_url || (m.media_url && m.media_mime?.startsWith("audio/"))
                            );
                            return (
                              <div className="space-y-1.5">
                                {hasPlayableAudio ? (
                                  <VoiceNotePlayer
                                    businessId={selectedBizId}
                                    messageId={m.id}
                                    localUrl={m.local_audio_url}
                                    mediaUrl={m.media_url}
                                  />
                                ) : (
                                  <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-800 dark:text-emerald-200">
                                    <span>Voice Note</span>
                                  </div>
                                )}
                                {transcriptText && (
                                  <div>
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedTranscripts((prev) => ({
                                          ...prev,
                                          [transcriptKey]: !prev[transcriptKey],
                                        }))
                                      }
                                      className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                                    >
                                      {isExpanded ? "Hide Transcript" : "Show Transcript"}
                                    </button>
                                    {isExpanded && (
                                      <div className="mt-1 p-2 rounded-xl bg-black/5 dark:bg-white/10 text-xs leading-relaxed">
                                        {transcriptText}
                                      </div>
                                    )}
                                  </div>
                                )}
                              </div>
                            );
                          })() : /^\[(Attached[^\]]*|PDF File|File):/i.test(m.content) ? (() => {
                            const attKey = `att-${m.id ?? i}-${m.created_at ?? ""}`;
                            const isExpanded = Boolean(expandedTranscripts[attKey]);
                            const lines = m.content.split("\n");
                            const headerLine = lines[0] || "";
                            const nameMatch = headerLine.match(/^\[(?:Attached[^:]*|PDF File|File):\s*([^\]]+)\]/i);
                            const displayName = m.media_name || (nameMatch ? nameMatch[1].trim() : "Attachment");
                            const restText = lines.slice(1).join("\n").trim();
                            const captionMatch = restText.match(/Customer note:\s*([\s\S]+)$/i);
                            const captionText = captionMatch ? captionMatch[1].trim() : "";
                            const extractedBody = captionMatch
                              ? restText.slice(0, captionMatch.index).trim()
                              : restText;
                            return (
                              <div className="space-y-1.5">
                                {captionText && <div className="leading-relaxed">{captionText}</div>}
                                {!m.media_url && (
                                  <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-black/5 dark:bg-white/10 text-xs font-semibold">
                                    <span>{displayName}</span>
                                  </div>
                                )}
                                {extractedBody && (
                                  <div>
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedTranscripts((prev) => ({
                                          ...prev,
                                          [attKey]: !prev[attKey],
                                        }))
                                      }
                                      className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                                    >
                                      {isExpanded ? "Hide Extracted Text" : "Show Extracted Text"}
                                    </button>
                                    {isExpanded && (
                                      <div className="mt-1 p-2 rounded-xl bg-black/5 dark:bg-white/10 text-xs leading-relaxed">
                                        {extractedBody}
                                      </div>
                                    )}
                                  </div>
                                )}
                              </div>
                            );
                          })() : (
                            <>
                              <div className="leading-relaxed">
                                {renderMessageWithLinks(m.content, (url) => {
                                  navigator.clipboard?.writeText(url);
                                  notify(`Copied ${url}`, "Link Copied");
                                })}
                              </div>
                              {(m.has_audio || m.local_audio_url || (m.media_url && m.media_mime?.startsWith("audio/"))) && (
                                <VoiceNotePlayer
                                  businessId={selectedBizId}
                                  messageId={m.id}
                                  localUrl={m.local_audio_url}
                                  mediaUrl={m.media_url}
                                />
                              )}
                            </>
                          )}
                          {m.media_url && !m.media_mime?.startsWith("audio/") && (
                            m.media_mime?.startsWith("image/") ? (
                              <a href={m.media_url} target="_blank" rel="noopener noreferrer" className="block mt-1.5">
                                <img
                                  src={m.media_url}
                                  alt={m.media_name || "Attachment"}
                                  className="rounded-xl max-h-48 object-cover border border-gray-200 dark:border-slate-700"
                                />
                              </a>
                            ) : (
                              <a
                                href={m.media_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="mt-1.5 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-sky-50 dark:bg-sky-500/20 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 text-[11px] font-semibold underline"
                              >
                                Open File: {m.media_name || "Attachment"}
                              </a>
                            )
                          )}
                          <div className="text-[10px] text-gray-500 dark:text-slate-200 mt-1 flex items-center justify-end gap-1.5">
                            {!isDemoSandbox && typeof m.id === "number" && (
                              <button
                                type="button"
                                onClick={() => handleDeleteMessage(m.id as number)}
                                title="Delete message from store"
                                aria-label="Delete message"
                                className="p-0.5 rounded text-rose-500 hover:text-rose-700 dark:text-rose-400 dark:hover:text-rose-300 cursor-pointer transition"
                              >
                                <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                                </svg>
                              </button>
                            )}
                            <span>{formatChatTime(m.created_at)}</span>
                            {m.role === "user" && <span className="text-sky-500 font-bold">&#10003;&#10003;</span>}
                          </div>
                        </div>

                        {m.order_created && (
                          <div className="mt-1.5 bg-emerald-50 dark:bg-emerald-500/20 border border-emerald-300 dark:border-emerald-500/40 text-emerald-900 dark:text-emerald-100 rounded-xl px-3 py-2 text-xs max-w-[88%] sm:max-w-[78%] shadow-2xs">
                            <span className="font-bold">Order #{m.order_created.order_id} Captured:</span>{" "}
                            {m.order_created.item_summary} ({formatNgn(m.order_created.amount_ngn)})
                          </div>
                        )}
                      </div>
                    ))
                  )}
                  {sendingChat && (
                    <div className="flex items-start">
                      <div className="bg-white dark:bg-[#202C33] border border-gray-200 dark:border-slate-700 rounded-2xl px-3.5 py-2.5 text-xs text-emerald-700 dark:text-emerald-300 font-semibold flex items-center gap-2 shadow-2xs">
                        <span className="flex items-center gap-1">
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-bounce" />
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-bounce [animation-delay:150ms]" />
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-bounce [animation-delay:300ms]" />
                        </span>
                        <span>{composerMode === "human_reply" ? "Sending..." : "Typing..."}</span>
                      </div>
                    </div>
                  )}
                </div>
                {showScrollBottom && (
                  <button
                    type="button"
                    onClick={() => {
                      const c = chatContainerRef.current;
                      if (c) c.scrollTo({ top: c.scrollHeight, behavior: "smooth" });
                      setShowScrollBottom(false);
                    }}
                    title="Jump to latest message"
                    className="absolute bottom-3 right-3 z-10 w-9 h-9 rounded-full bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-600 shadow-md flex items-center justify-center text-emerald-700 dark:text-emerald-300 font-bold text-sm hover:bg-emerald-50 dark:hover:bg-slate-700 cursor-pointer"
                  >
                    &darr;
                  </button>
                )}
                </div>

                {/* Composer Mode Toggle + Input */}
                <div className="bg-gray-100 dark:bg-slate-900 border-t border-gray-200 dark:border-slate-700/80 p-2 sm:p-3 space-y-2">
                  {!isDemoSandbox && (() => {
                    const activeConv = conversations.find((c) => c.customer_phone === customerPhone);
                    const isActiveChatPaused = Boolean(activeConv?.ai_paused);
                    return (
                      <>
                        {isActiveChatPaused && (
                          <div className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-xl bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-500/40 text-[11px] text-amber-900 dark:text-amber-100">
                            <span className="font-semibold">
                              AI Paused for this chat. Reply as Store mode is active.
                            </span>
                            <button
                              type="button"
                              onClick={() => handleToggleAiPause(customerPhone, false)}
                              className="font-bold text-emerald-700 dark:text-emerald-300 hover:underline shrink-0 cursor-pointer"
                            >
                              Resume AI
                            </button>
                          </div>
                        )}
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <div className="grid grid-cols-2 w-full sm:w-auto sm:inline-flex bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 rounded-lg p-0.5">
                            <button
                              type="button"
                              disabled={isActiveChatPaused}
                              title={isActiveChatPaused ? "Resume AI to test Customer (AI) replies" : "Simulate a customer message to test AI replies"}
                              onClick={() => setComposerMode("customer_ai")}
                              className={`px-2.5 py-1.5 sm:py-1 rounded-md font-semibold cursor-pointer truncate disabled:opacity-40 disabled:cursor-not-allowed ${
                                composerMode === "customer_ai" ? "bg-emerald-600 text-white" : "text-gray-600 dark:text-slate-100"
                              }`}
                            >
                              <span className="sm:hidden">Customer (AI)</span>
                              <span className="hidden sm:inline">Simulate Customer (AI Replies)</span>
                            </button>
                            <button
                              type="button"
                              disabled={!hasStoreFeature("feature_human_takeover")}
                              title={
                                !hasStoreFeature("feature_human_takeover")
                                  ? "Human Takeover & Direct Store Reply requires upgrading your WhatsFlow plan"
                                  : undefined
                              }
                              onClick={() => {
                                if (!hasStoreFeature("feature_human_takeover") || composerMode === "human_reply") return;
                                confirmAction({
                                  title: "Switch to Reply as Store?",
                                  message: `Messages sent in Reply as Store mode go directly to ${customerPhone || "this customer"} on WhatsApp as your business.`,
                                  confirmLabel: "Yes, Reply as Store",
                                  cancelLabel: "Cancel",
                                  variant: "emerald",
                                  onConfirm: () => {
                                    setComposerMode("human_reply");
                                    setChatAttachment(null);
                                  },
                                });
                              }}
                              className={`px-2.5 py-1.5 sm:py-1 rounded-md font-semibold cursor-pointer truncate disabled:opacity-40 disabled:cursor-not-allowed ${
                                composerMode === "human_reply" ? "bg-gray-900 dark:bg-slate-700 text-white" : "text-gray-600 dark:text-slate-100"
                              }`}
                            >
                              <span className="sm:hidden">{hasStoreFeature("feature_human_takeover") ? "Reply as Store" : "Takeover (Locked)"}</span>
                              <span className="hidden sm:inline">
                                {hasStoreFeature("feature_human_takeover") ? "Human Takeover (Reply as Store)" : "Human Takeover (Upgrade Plan)"}
                              </span>
                            </button>
                          </div>
                        </div>
                      </>
                    );
                  })()}

                  {!isDemoSandbox && composerMode === "human_reply" && (
                    <div className="space-y-1.5">
                      <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 text-[11px]">
                        {[
                          {
                            label: "Bank Details",
                            text: activeBiz?.bank_details?.trim()
                              ? `Here are our bank transfer details: ${activeBiz.bank_details.trim()}`
                              : "Please share your preferred payment method or let us know once you are ready to transfer.",
                          },
                          {
                            label: "Payment Confirmed",
                            text: "Thank you! Your payment has been confirmed and we are processing your order right away.",
                          },
                          {
                            label: "Out for Delivery",
                            text: "Good news! Your order is out for delivery and our rider will reach out shortly.",
                          },
                          {
                            label: "Following Up",
                            text: "Thank you for reaching out. I am checking on this for you right now and will update you shortly.",
                          },
                        ].map((tpl) => (
                          <button
                            key={tpl.label}
                            type="button"
                            onClick={() => {
                              setChatInput(tpl.text);
                              setTimeout(() => chatInputRef.current?.focus(), 30);
                            }}
                            className="shrink-0 px-2.5 py-1 rounded-full bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-700 dark:text-slate-200 hover:border-emerald-500 hover:text-emerald-700 dark:hover:text-emerald-300 font-semibold cursor-pointer transition"
                          >
                            + {tpl.label}
                          </button>
                        ))}
                        {customQuickReplies.map((qr, idx) => (
                          <div key={`${idx}-${qr.slice(0, 12)}`} className="shrink-0 inline-flex items-center gap-1 rounded-full bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-700 px-2.5 py-1">
                            <button
                              type="button"
                              onClick={() => {
                                setChatInput(qr);
                                setTimeout(() => chatInputRef.current?.focus(), 30);
                              }}
                              className="text-emerald-800 dark:text-emerald-200 font-semibold cursor-pointer max-w-[160px] truncate"
                              title={qr}
                            >
                              + {qr}
                            </button>
                            {editingQuickReplies && (
                              <button
                                type="button"
                                disabled={savingQuickReplies}
                                onClick={async () => {
                                  const nextList = customQuickReplies.filter((_, i) => i !== idx);
                                  setSavingQuickReplies(true);
                                  try {
                                    const r = await apiFetch(`/api/v1/businesses/${selectedBizId}/quick-replies`, {
                                      method: "PUT",
                                      headers: { "Content-Type": "application/json" },
                                      body: JSON.stringify({ quick_replies: nextList }),
                                    });
                                    if (r.ok) setCustomQuickReplies(nextList);
                                  } finally {
                                    setSavingQuickReplies(false);
                                  }
                                }}
                                className="text-rose-600 font-black cursor-pointer leading-none"
                                title="Remove quick reply"
                              >
                                &times;
                              </button>
                            )}
                          </div>
                        ))}
                        <button
                          type="button"
                          disabled={!hasStoreFeature("feature_chatbox_quick_replies")}
                          title={!hasStoreFeature("feature_chatbox_quick_replies") ? "Editing custom quick replies requires a higher WhatsFlow plan" : undefined}
                          onClick={() => setEditingQuickReplies((v) => !v)}
                          className="shrink-0 px-2.5 py-1 rounded-full border border-dashed border-gray-300 dark:border-slate-600 text-gray-500 dark:text-slate-300 hover:text-emerald-600 font-semibold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                        >
                          {editingQuickReplies ? "Done Editing" : hasStoreFeature("feature_chatbox_quick_replies") ? "Edit Quick Replies" : "Quick Replies (Upgrade)"}
                        </button>
                      </div>
                      {editingQuickReplies && (
                        <div className="flex items-center gap-1.5">
                          <input
                            type="text"
                            value={newQuickReplyText}
                            onChange={(e) => setNewQuickReplyText(e.target.value)}
                            placeholder="Add reusable quick reply (e.g. Pickup is open 9am-6pm Mon-Sat)..."
                            className="flex-1 px-2.5 py-1.5 rounded-lg border border-gray-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                          />
                          <button
                            type="button"
                            disabled={savingQuickReplies || !newQuickReplyText.trim()}
                            onClick={async () => {
                              const trimmed = newQuickReplyText.trim();
                              if (!trimmed) return;
                              const nextList = [...customQuickReplies, trimmed];
                              setSavingQuickReplies(true);
                              try {
                                const r = await apiFetch(`/api/v1/businesses/${selectedBizId}/quick-replies`, {
                                  method: "PUT",
                                  headers: { "Content-Type": "application/json" },
                                  body: JSON.stringify({ quick_replies: nextList }),
                                });
                                if (r.ok) {
                                  setCustomQuickReplies(nextList);
                                  setNewQuickReplyText("");
                                }
                              } finally {
                                setSavingQuickReplies(false);
                              }
                            }}
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                          >
                            {savingQuickReplies ? "Saving..." : "Add"}
                          </button>
                        </div>
                      )}
                    </div>
                  )}

                  {chatAttachment && (
                    <div className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-xl bg-emerald-50 dark:bg-emerald-500/20 border border-emerald-200 dark:border-emerald-500/40 text-xs text-emerald-900 dark:text-emerald-100">
                      <span className="truncate font-semibold">Attached: {chatAttachment.name}</span>
                      <button
                        type="button"
                        onClick={() => setChatAttachment(null)}
                        className="text-rose-600 dark:text-rose-300 font-bold cursor-pointer shrink-0"
                        title="Remove file"
                      >
                        &times;
                      </button>
                    </div>
                  )}

                  {recordingVoice ? (
                    <div className="flex items-center justify-between gap-2 bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-500/40 rounded-xl px-3 py-2">
                      <div className="flex items-center gap-2 text-xs font-bold text-rose-700 dark:text-rose-200">
                        <span className="w-2.5 h-2.5 rounded-full bg-rose-600 animate-ping" />
                        <span>
                          Recording voice note ({Math.floor(recordingSeconds / 60)}:
                          {String(recordingSeconds % 60).padStart(2, "0")})
                        </span>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={() => stopVoiceRecording(true)}
                          className="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-white dark:bg-slate-800 text-gray-700 dark:text-slate-200 border border-gray-200 dark:border-slate-700 cursor-pointer"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          onClick={() => stopVoiceRecording(false)}
                          className="px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
                        >
                          Send Voice
                        </button>
                      </div>
                    </div>
                  ) : (
                    <form onSubmit={handleSendMessage} className="flex items-end gap-2 min-w-0">
                      {!isDemoSandbox && (
                        <>
                          <label
                            title={
                              !hasStoreFeature("feature_visual_product_search")
                                ? "Upgrade your WhatsFlow plan for product photo & file scanning"
                                : composerMode === "human_reply"
                                ? "Send image, PDF, or document directly to customer on WhatsApp"
                                : "Attach image, PDF, or text file for AI to read"
                            }
                            className={`p-2.5 rounded-xl bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-600 dark:text-slate-200 hover:text-emerald-600 dark:hover:text-emerald-300 transition shrink-0 ${
                              !customerPhone || sendingChat || !hasStoreFeature("feature_visual_product_search")
                                ? "opacity-40 pointer-events-none"
                                : "cursor-pointer"
                            }`}
                          >
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" d="M18.375 12.739l-7.693 7.693a4.5 4.5 0 01-6.364-6.364l10.94-10.94A3 3 0 1119.5 7.372L8.552 18.32m.009-.01l-.01.01m5.699-9.941l-7.81 7.81a1.5 1.5 0 002.112 2.13" />
                            </svg>
                            <input
                              type="file"
                              accept=".png,.jpg,.jpeg,.webp,.pdf,.txt,.csv,.md"
                              disabled={!customerPhone || sendingChat || !hasStoreFeature("feature_visual_product_search")}
                              onChange={(e) => {
                                const f = e.target.files?.[0] || null;
                                e.target.value = "";
                                if (f) setChatAttachment(f);
                              }}
                              className="hidden"
                            />
                          </label>
                          <button
                            type="button"
                            disabled={!customerPhone || sendingChat || !hasStoreFeature("feature_voice_notes")}
                            onClick={startVoiceRecording}
                            title={!hasStoreFeature("feature_voice_notes") ? "Voice notes require upgrading your WhatsFlow plan" : "Record a voice note"}
                            aria-label="Record voice note"
                            className="p-2.5 rounded-xl bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-600 dark:text-slate-200 hover:text-rose-600 dark:hover:text-rose-300 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer shrink-0 transition"
                          >
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" d="M12 18.75a6 6 0 006-6v-1.5m-6 7.5a6 6 0 01-6-6v-1.5m6 7.5v3.75m-3.75 0h7.5M12 15.75a3 3 0 01-3-3V4.5a3 3 0 116 0v8.25a3 3 0 01-3 3z" />
                            </svg>
                          </button>
                        </>
                      )}
                      <textarea
                        ref={chatInputRef}
                        rows={1}
                        value={chatInput}
                        onChange={(e) => {
                          setChatInput(e.target.value);
                          e.currentTarget.style.height = "auto";
                          e.currentTarget.style.height = `${Math.min(e.currentTarget.scrollHeight, 112)}px`;
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && !e.shiftKey) {
                            e.preventDefault();
                            void handleSendMessage(e as unknown as React.FormEvent);
                          }
                        }}
                        disabled={!isDemoSandbox && !customerPhone}
                        placeholder={
                          !isDemoSandbox && !customerPhone
                            ? "Select a chat first..."
                            : chatAttachment
                            ? "Add a caption (optional)..."
                            : composerMode === "human_reply"
                            ? "Reply as store..."
                            : "Type a message..."
                        }
                        className="flex-1 min-w-0 min-h-[42px] leading-5 bg-white dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-2xl px-3.5 py-[10px] text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-50 resize-none max-h-28 overflow-y-auto"
                      />
                      <button
                        type="submit"
                        disabled={sendingChat || (!isDemoSandbox && !customerPhone) || (!chatInput.trim() && !chatAttachment)}
                        className={`px-4 sm:px-5 py-2.5 rounded-xl text-xs sm:text-sm font-bold text-white shadow-xs disabled:opacity-50 cursor-pointer shrink-0 ${
                          composerMode === "human_reply"
                            ? "bg-gray-900 dark:bg-slate-700 hover:bg-gray-800 dark:hover:bg-slate-600"
                            : "bg-emerald-600 hover:bg-emerald-700"
                        }`}
                      >
                        Send
                      </button>
                    </form>
                  )}
                </div>
              </div>
            </div>
          </section>
        )}

        {/* TAB 2: ORDERS (Inventory_Jimm ResponsiveMobileCard + Desktop Table + Pagination) */}
        {activeTab === "orders" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="Live Customer Orders & Payment Tracking"
              description="Customer names, phone numbers, and real order records are protected in Public Demo Mode. Unlock with your Owner Passcode to manage orders."
              features={[
                { title: "Paystack & Flutterwave Auto-Paid", detail: "Signed webhooks automatically verify payments, mark orders paid, and send WhatsApp receipts." },
                { title: "10-Minute Duplicate Order Guard", detail: "Prevents accidental duplicate pending orders when customers send multiple messages." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : (
          <section className="space-y-4">
            {/* Search, Filter Pills & Export Toolbar */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-3.5 sm:p-4 shadow-2xs space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                <input
                  value={orderSearch}
                  onChange={(e) => {
                    setOrderSearch(e.target.value);
                    setOrderPage(1);
                  }}
                  placeholder="Search by order #, customer name, phone, or item..."
                  className="flex-1 min-w-0 w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3.5 py-2 text-xs sm:text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    disabled={loadingOrders}
                    onClick={() => loadOrders(selectedBizId)}
                    className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-700 dark:text-white rounded-xl cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                  >
                    <ButtonLoader busy={loadingOrders} busyText="Refreshing..." idleText="Refresh" />
                  </button>
                  <button
                    type="button"
                    onClick={handleOpenOrdersExport}
                    disabled={!hasStoreFeature("feature_data_exports") || filteredOrders.length === 0}
                    title={!hasStoreFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to export orders" : undefined}
                    className="px-3.5 py-2 text-xs font-semibold bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl disabled:opacity-40 cursor-pointer"
                  >
                    {hasStoreFeature("feature_data_exports") ? "Export" : "Export (Upgrade Plan)"}
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {["all", "pending", "paid", "fulfilled", "cancelled"].map((st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => {
                      setOrderStatusFilter(st);
                      setOrderPage(1);
                    }}
                    className={`px-3 py-1 rounded-full text-xs font-semibold capitalize border transition cursor-pointer shrink-0 ${
                      orderStatusFilter === st
                        ? "bg-emerald-600 text-white border-emerald-600"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-white border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-700"
                    }`}
                  >
                    {st}
                  </button>
                ))}
              </div>
            </div>

            {(loadingBusinesses || loadingOrders) && orders.length === 0 ? (
              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 overflow-hidden">
                <TableSectionSkeleton
                  rows={5}
                  cols={6}
                  label={`Fetching orders for ${activeBiz?.name || "your store"}...`}
                />
              </div>
            ) : (
              <>
                {/* MOBILE VIEW: 3-Tier ResponsiveMobileCard (Inventory_Jimm Standard) */}
                <div className="block md:hidden space-y-3">
                  {paginatedOrders.length === 0 ? (
                    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 py-12 text-center text-gray-400 text-sm">
                      No orders match your current filter.
                    </div>
                  ) : (
                    paginatedOrders.map((order) => (
                      <ResponsiveMobileCard
                        key={order.id}
                        avatar={<span className="font-extrabold text-xs">#{order.id}</span>}
                        title={order.customer_name || "WhatsApp Customer"}
                        onTitleClick={() => setSelectedOrder(order)}
                        subtitle={`${formatDateTime(order.created_at)} • ${order.customer_phone}`}
                        badge={getStatusBadge(order.payment_status)}
                        rows={[
                          { label: "Order Items", value: order.item_summary },
                          { label: "Total Amount", value: formatNgn(order.amount_ngn), highlight: true },
                          { label: "Payment Method", value: formatPaymentMethod(order.payment_method) },
                          ...(order.payment_url
                            ? [
                                {
                                  label: "Payment Link",
                                  value: (
                                    <a
                                      href={order.payment_url}
                                      target="_blank"
                                      rel="noreferrer"
                                      className="text-sky-600 dark:text-sky-300 underline font-semibold"
                                    >
                                      Open Payment Link
                                    </a>
                                  ),
                                },
                              ]
                            : []),
                        ]}
                        onView={() => setSelectedOrder(order)}
                        onDelete={() => handleDeleteOrder(order.id)}
                        extraActions={[
                          <select
                            key="status"
                            value={order.payment_status}
                            onChange={(e) => handleStatusChange(order.id, e.target.value as Order["payment_status"])}
                            className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-lg px-2 py-1 text-xs font-semibold"
                          >
                            <option value="pending">pending</option>
                            <option value="paid">paid</option>
                            <option value="fulfilled">fulfilled</option>
                            <option value="cancelled">cancelled</option>
                          </select>,
                          ...(order.payment_status === "pending"
                            ? [
                                {
                                  label: "Remind",
                                  variant: "warning" as const,
                                  onClick: () => handleRemindOrder(order),
                                },
                              ]
                            : []),
                          {
                            label: "Chat",
                            variant: "primary",
                            onClick: () => {
                              handleSelectConversation(order.customer_phone);
                              setActiveTab("chat");
                            },
                          },
                        ]}
                      />
                    ))
                  )}
                  {filteredOrders.length > 0 && (
                    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 overflow-hidden">
                      <Pagination
                        currentPage={safeOrderPage}
                        totalItems={filteredOrders.length}
                        pageSize={orderPageSize}
                        onPageChange={setOrderPage}
                        onPageSizeChange={setOrderPageSize}
                        itemName="orders"
                      />
                    </div>
                  )}
                </div>

                {/* DESKTOP VIEW: Full Data Table + Pagination */}
                <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 shadow-2xs overflow-hidden">
                  <div className="overflow-x-auto w-full">
                    <table className="w-full text-left text-xs [&_th]:px-3.5 [&_th]:py-3 [&_td]:px-3.5 [&_td]:py-3">
                      <thead>
                        <tr className="bg-gray-50 dark:bg-slate-800/80 border-b border-gray-200 dark:border-slate-700/80 text-gray-700 dark:text-slate-200 text-[11px] font-bold uppercase tracking-wider">
                          <th>Order # / Time</th>
                          <th>Customer</th>
                          <th>Order Summary</th>
                          <th>Amount</th>
                          <th>Status</th>
                          <th className="text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-200 dark:divide-slate-800">
                        {paginatedOrders.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-12 text-center text-gray-400 text-sm">
                              No orders match your current search or filter.
                            </td>
                          </tr>
                        ) : (
                          paginatedOrders.map((order) => (
                            <tr key={order.id} className="hover:bg-gray-50 dark:hover:bg-slate-800/70 transition-colors">
                              <td className="whitespace-nowrap">
                                <button
                                  type="button"
                                  onClick={() => setSelectedOrder(order)}
                                  className="font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                                >
                                  ORD-{order.id}
                                </button>
                                <div className="text-[11px] text-gray-500 dark:text-slate-200 mt-0.5">{formatDateTime(order.created_at)}</div>
                              </td>
                              <td>
                                <div className="font-bold text-gray-900 dark:text-white">{order.customer_name || "WhatsApp Customer"}</div>
                                <div className="text-[11px] font-mono text-gray-500 dark:text-slate-200">{order.customer_phone}</div>
                              </td>
                              <td className="max-w-xs text-gray-800 dark:text-slate-100 font-medium">{order.item_summary}</td>
                              <td className="whitespace-nowrap">
                                <div className="font-bold text-emerald-700 dark:text-emerald-300">{formatNgn(order.amount_ngn)}</div>
                                <div className="text-[11px] font-medium text-gray-600 dark:text-slate-200 mt-0.5">
                                  {formatPaymentMethod(order.payment_method)}
                                </div>
                                {order.payment_url && (
                                  <a
                                    href={order.payment_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="text-[11px] text-sky-600 dark:text-sky-300 underline"
                                  >
                                    Payment Link
                                  </a>
                                )}
                              </td>
                              <td>
                                <select
                                  value={order.payment_status}
                                  onChange={(e) =>
                                    handleStatusChange(order.id, e.target.value as Order["payment_status"])
                                  }
                                  className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border capitalize cursor-pointer ${getStatusPillClass(
                                    order.payment_status
                                  )}`}
                                >
                                  <option value="pending">pending</option>
                                  <option value="paid">paid</option>
                                  <option value="fulfilled">fulfilled</option>
                                  <option value="cancelled">cancelled</option>
                                </select>
                              </td>
                              <td className="text-right whitespace-nowrap space-x-1.5">
                                <button
                                  type="button"
                                  onClick={() => setSelectedOrder(order)}
                                  className="px-2.5 py-1 text-xs font-semibold bg-sky-50 dark:bg-sky-500/20 hover:bg-sky-100 dark:hover:bg-sky-500/30 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 rounded-lg cursor-pointer"
                                >
                                  View
                                </button>
                                <button
                                  type="button"
                                  onClick={() => {
                                    handleSelectConversation(order.customer_phone);
                                    setActiveTab("chat");
                                  }}
                                  className="px-2.5 py-1 text-xs font-semibold bg-emerald-50 dark:bg-emerald-500/20 hover:bg-emerald-100 dark:hover:bg-emerald-500/30 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40 rounded-lg cursor-pointer"
                                >
                                  Chat
                                </button>
                                {order.payment_status === "pending" && (
                                  <button
                                    type="button"
                                    onClick={() => handleRemindOrder(order)}
                                    className="px-2.5 py-1 text-xs font-semibold bg-amber-50 dark:bg-amber-500/20 hover:bg-amber-100 dark:hover:bg-amber-500/30 text-amber-800 dark:text-amber-200 border border-amber-200 dark:border-amber-500/40 rounded-lg cursor-pointer"
                                  >
                                    Remind
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => handleDeleteOrder(order.id)}
                                  className="px-2.5 py-1 text-xs font-semibold bg-red-50 dark:bg-rose-500/20 hover:bg-red-100 dark:hover:bg-rose-500/30 text-red-700 dark:text-rose-200 border border-red-200 dark:border-rose-500/40 rounded-lg cursor-pointer"
                                >
                                  Delete
                                </button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                  <Pagination
                    currentPage={safeOrderPage}
                    totalItems={filteredOrders.length}
                    pageSize={orderPageSize}
                    onPageChange={setOrderPage}
                    onPageSizeChange={setOrderPageSize}
                    itemName="orders"
                  />
                </div>
              </>
            )}
          </section>
          ))}

        {/* TAB 3: CATALOG & KNOWLEDGE BASE */}
        {activeTab === "catalog" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="PDF & Price List Hybrid RAG Knowledge Base"
              description="Business product catalogs and PDF knowledge bases are protected in Public Demo Mode. Unlock Owner Mode to upload or manage store catalogs."
              features={[
                { title: "Batch PDF & Text Embeddings", detail: "Upload product PDFs or price lists once and query them in milliseconds with pgvector + tsvector." },
                { title: "Per-Business Tenant Isolation", detail: "Each store's catalog and chat memory stays strictly isolated in PostgreSQL." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : (
          <section className="space-y-5">
            {/* Guide for Business Owners / Buyers */}
            <div className="bg-emerald-50/80 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-500/30 rounded-2xl p-4 space-y-2">
              <div className="text-xs sm:text-sm font-extrabold text-emerald-950 dark:text-emerald-100">
                What to Upload So Your AI Feels 100% Real &amp; Accurate
              </div>
              <p className="text-xs text-emerald-900 dark:text-emerald-200 leading-relaxed">
                For best results, upload separate files (or PDF brochures/menus) for: <strong>1) Price List &amp; Stock</strong>,{" "}
                <strong>2) Delivery Fees, Pickup Address &amp; Hours</strong>, <strong>3) Extra Services (repairs, swaps, custom orders) &amp; FAQs</strong>, and{" "}
                <strong>4) Return &amp; Bulk Discount Policies</strong>. Click any template below to pre-fill and edit!
              </p>
            </div>

            {!hasStoreFeature("feature_catalog_manual") && (
              <div className="rounded-2xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/70 dark:bg-amber-950/25 p-4 text-xs font-semibold text-amber-900 dark:text-amber-200">
                Manual PDF, Text &amp; Website Knowledge Uploads are locked on your current plan ({activeBiz?.subscription_plan_name || "Current Plan"}). Upgrade your Business plan via Super Admin to add or replace custom catalog sources.
              </div>
            )}

            <div className={`grid md:grid-cols-2 gap-4 sm:gap-5 ${!hasStoreFeature("feature_catalog_manual") ? "opacity-50 pointer-events-none select-none" : ""}`}>
              <form
                onSubmit={handleSaveCatalogText}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-4 sm:p-5 shadow-2xs space-y-3.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="font-bold text-base text-gray-900 dark:text-white">Paste Text Price List / Business Info</h2>
                  <label className="inline-flex items-center gap-1.5 text-[11px] font-bold px-3 py-1.5 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-100 border border-gray-200 dark:border-slate-700 cursor-pointer transition">
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" />
                    </svg>
                    <span>Import .txt / .csv</span>
                    <input
                      type="file"
                      accept=".txt,.md,.csv,.json,.pdf"
                      onChange={handleImportTextFile}
                      className="hidden"
                    />
                  </label>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {KNOWLEDGE_TEMPLATES.map((tpl) => (
                    <button
                      key={tpl.filename}
                      type="button"
                      onClick={() => {
                        setCatalogFilename(tpl.filename);
                        setCatalogText(tpl.content);
                      }}
                      className="text-[11px] font-semibold px-2.5 py-1 rounded-full bg-emerald-50 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40 hover:bg-emerald-100 dark:hover:bg-emerald-500/30 transition cursor-pointer"
                    >
                      + {tpl.label}
                    </button>
                  ))}
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-600 dark:text-slate-100 mb-1">
                    Source Name (re-uploading same name updates it cleanly)
                  </label>
                  <div className="relative">
                    <input
                      value={catalogFilename}
                      onChange={(e) => setCatalogFilename(e.target.value)}
                      placeholder="e.g. price_list.txt or services_and_faq.txt"
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 pr-8 text-sm"
                    />
                    {catalogFilename && (
                      <button
                        type="button"
                        onClick={() => setCatalogFilename("")}
                        aria-label="Clear source name"
                        className="absolute right-2.5 top-1/2 -translate-y-1/2 text-gray-400 hover:text-rose-500 text-sm font-bold cursor-pointer"
                      >
                        &times;
                      </button>
                    )}
                  </div>
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-600 dark:text-slate-100 mb-1">
                    Products, Prices, Delivery Fees &amp; Policies
                  </label>
                  <textarea
                    rows={6}
                    value={catalogText}
                    onChange={(e) => setCatalogText(e.target.value)}
                    placeholder="Paste your catalog items, prices, stock notes, and delivery fees..."
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm"
                    required
                  />
                </div>
                <button
                  type="submit"
                  disabled={savingCatalog}
                  className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl text-sm font-bold disabled:opacity-60 cursor-pointer flex items-center justify-center"
                >
                  <ButtonLoader busy={savingCatalog} busyText="Indexing Catalog..." idleText="Save & Index Text Catalog" />
                </button>
              </form>

              <form
                onSubmit={handleUploadCatalogPdf}
                className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-4 sm:p-5 shadow-2xs space-y-3.5 flex flex-col justify-between"
              >
                <div className="space-y-3">
                  <h2 className="font-bold text-base text-gray-900 dark:text-white">Upload PDF Catalog / Brochure</h2>
                  <p className="text-xs text-gray-600 dark:text-slate-100 leading-relaxed">
                    Upload a business PDF menu, property brochure, or product price sheet. WhatsFlow AI chunks, embeds,
                    and isolates it strictly for <strong>{activeBiz?.name}</strong>.
                  </p>
                  <FileUploadDropzone
                    kind="pdf"
                    accept=".pdf"
                    file={pdfFile}
                    disabled={savingCatalog}
                    title="Click to choose PDF catalog or drag & drop here"
                    subtitle="Supported: .pdf product sheets, menus & brochures"
                    onFileSelect={(f) => {
                      setPdfFile(f);
                      if (f) setCatalogFilename(f.name);
                    }}
                  />
                </div>
                <button
                  type="submit"
                  disabled={savingCatalog || !pdfFile}
                  className="w-full bg-sky-600 hover:bg-sky-700 text-white py-2.5 rounded-xl text-sm font-bold disabled:opacity-50 cursor-pointer flex items-center justify-center"
                >
                  <ButtonLoader busy={savingCatalog} busyText="Uploading & Indexing..." idleText="Upload & Index PDF" />
                </button>
              </form>
            </div>

            <form
              onSubmit={handleImportCatalogUrl}
              className={`bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-4 sm:p-5 shadow-2xs space-y-3 ${!hasStoreFeature("feature_catalog_manual") ? "opacity-50 pointer-events-none select-none" : ""}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="font-bold text-base text-gray-900 dark:text-white">Import Knowledge from Website URL</h2>
                  <p className="text-xs text-gray-600 dark:text-slate-300 mt-0.5">
                    Fetch your business homepage, pricing, about, or FAQ pages directly so the AI answers website &amp; company questions accurately.
                  </p>
                </div>
              </div>
              <div className="flex flex-col sm:flex-row gap-2.5">
                <input
                  type="url"
                  required
                  value={catalogUrl}
                  onChange={(e) => setCatalogUrl(e.target.value)}
                  placeholder="https://yourbusiness.com/about"
                  className="flex-1 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2 text-sm"
                />
                <button
                  type="submit"
                  disabled={savingCatalog || !catalogUrl.trim()}
                  className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-bold disabled:opacity-60 cursor-pointer shrink-0"
                >
                  <ButtonLoader busy={savingCatalog} busyText="Importing..." idleText="Import Website" />
                </button>
              </div>
              <label className="inline-flex items-center gap-2 text-xs text-gray-600 dark:text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={catalogUrlFollow}
                  onChange={(e) => setCatalogUrlFollow(e.target.checked)}
                  className="rounded text-indigo-600"
                />
                <span>Also scan up to 2 linked About / Pricing / FAQ pages on the same site</span>
              </label>
            </form>

            {/* Indexed Catalog Sources (Same ResponsiveMobileCard + Desktop Table System) */}
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-gray-900 dark:text-white">
                  Indexed Knowledge Sources ({catalogSources.length})
                </h3>
                <div className="flex items-center gap-2">
                  <SectionSyncBadge busy={(loadingBusinesses || loadingCatalog) && catalogSources.length > 0} label="Syncing sources..." />
                  <button
                    type="button"
                    disabled={!hasStoreFeature("feature_data_exports") || catalogSources.length === 0}
                    title={!hasStoreFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to export catalog sources" : undefined}
                    onClick={() =>
                      setExportDataset({
                        title: `${activeBiz?.name || "Store"} — Knowledge Base Sources`,
                        filenameBase: `whatsflow_knowledge_biz_${selectedBizId}`,
                        sheetName: "Knowledge Sources",
                        rows: catalogSources,
                        columns: [
                          { header: "Source File", accessor: (s: CatalogSource) => s.filename, width: 22 },
                          { header: "Chunks", accessor: (s: CatalogSource) => s.chunk_count, width: 10 },
                          { header: "Preview", accessor: (s: CatalogSource) => s.preview, width: 34 },
                          { header: "Cloud URL", accessor: (s: CatalogSource) => s.source_url || "", width: 24 },
                          { header: "Updated At", accessor: (s: CatalogSource) => formatDateTime(s.updated_at), width: 18 },
                        ],
                      })
                    }
                    className="px-3 py-1.5 text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl disabled:opacity-40 cursor-pointer"
                  >
                    {hasStoreFeature("feature_data_exports") ? "Export" : "Export (Locked)"}
                  </button>
                </div>
              </div>

              {/* Mobile Cards */}
              <div className="block md:hidden space-y-3">
                {(loadingBusinesses || loadingCatalog) && catalogSources.length === 0 ? (
                  <CardGridSkeleton count={2} label="Fetching catalog & knowledge sources..." />
                ) : catalogSources.length === 0 ? (
                  <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 py-8 text-center text-xs text-gray-400">
                    No catalog files indexed yet for this business.
                  </div>
                ) : (
                  catalogSources.map((src) => (
                    <ResponsiveMobileCard
                      key={src.filename}
                      avatar={<span className="text-xs font-bold">DOC</span>}
                      title={src.filename}
                      subtitle={`Updated ${formatDateTime(src.updated_at)}`}
                      badge={{ label: `${src.chunk_count} chunks`, variant: "emerald" }}
                      rows={[
                        { label: "Preview", value: `${src.preview}...` },
                        ...(src.source_url
                          ? [
                              {
                                label: "Cloud File",
                                value: (
                                  <a
                                    href={src.source_url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="text-sky-600 dark:text-sky-300 underline font-semibold"
                                  >
                                    Open Uploaded File
                                  </a>
                                ),
                              },
                            ]
                          : []),
                      ]}
                      onDelete={() => handleDeleteCatalog(src.filename)}
                      deleteTitle="Delete Catalog Source"
                    />
                  ))
                )}
              </div>

              {/* Desktop Table */}
              <div className="hidden md:block bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 shadow-2xs overflow-hidden">
                <table className="w-full text-left text-xs [&_th]:px-4 [&_th]:py-3 [&_td]:px-4 [&_td]:py-3">
                  <thead>
                    <tr className="bg-gray-50 dark:bg-slate-800/80 border-b border-gray-200 dark:border-slate-700/80 text-gray-700 dark:text-slate-200 text-[11px] font-bold uppercase tracking-wider">
                      <th>Source File</th>
                      <th>Chunks</th>
                      <th>Content Preview</th>
                      <th>Last Indexed</th>
                      <th className="text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 dark:divide-slate-800">
                    {(loadingBusinesses || loadingCatalog) && catalogSources.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="p-0">
                          <TableSectionSkeleton rows={3} cols={5} label="Fetching catalog & knowledge sources..." />
                        </td>
                      </tr>
                    ) : catalogSources.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-10 text-center text-gray-400">
                          No catalog files indexed yet for this business.
                        </td>
                      </tr>
                    ) : (
                      catalogSources.map((src) => (
                        <tr key={src.filename} className="hover:bg-gray-50 dark:hover:bg-slate-800/70">
                          <td className="font-bold text-gray-900 dark:text-white">{src.filename}</td>
                          <td>
                            <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40">
                              {src.chunk_count} chunks
                            </span>
                          </td>
                          <td className="text-gray-600 dark:text-slate-100 max-w-md truncate">{src.preview}...</td>
                          <td className="text-gray-500 dark:text-slate-200 whitespace-nowrap">{formatDateTime(src.updated_at)}</td>
                          <td className="text-right whitespace-nowrap space-x-2">
                            {src.source_url && (
                              <a
                                href={src.source_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-block px-2.5 py-1 text-xs font-semibold bg-sky-50 dark:bg-sky-500/20 hover:bg-sky-100 dark:hover:bg-sky-500/30 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40 rounded-lg"
                              >
                                View File
                              </a>
                            )}
                            <button
                              type="button"
                              onClick={() => handleDeleteCatalog(src.filename)}
                              className="px-2.5 py-1 text-xs font-semibold bg-red-50 dark:bg-rose-500/20 hover:bg-red-100 dark:hover:bg-rose-500/30 text-red-700 dark:text-rose-200 border border-red-200 dark:border-rose-500/40 rounded-lg cursor-pointer"
                            >
                              Delete
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
          ))}

        {/* TAB 4: STAFF, ROLE PERMISSIONS & SECURITY PINS */}
        {activeTab === "staff" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="Staff Recognition, Role Permissions & Security PINs"
              description="Manage registered staff phone numbers, role-based AI access rules, and Developer/Staff PINs in Owner Mode."
              features={[
                { title: "Staff Recognition", detail: "AI greets registered staff by first name and shares internal metrics based on their role." },
                { title: "Customer Privacy & PINs", detail: "Customers only see product prices & availability, while PINs protect Staff and Developer settings." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : activeBiz?.has_staff_pin && !staffTabUnlocked ? (
            <div className="max-w-lg mx-auto bg-white dark:bg-slate-900 rounded-3xl border border-amber-200 dark:border-amber-500/40 shadow-xs p-6 text-center space-y-4">
              <div className="w-12 h-12 rounded-2xl bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 mx-auto flex items-center justify-center font-black">
                PIN
              </div>
              <div className="space-y-1">
                <h2 className="text-base font-extrabold text-gray-900 dark:text-white">
                  Staff &amp; Role Security PIN Required
                </h2>
                <p className="text-xs text-gray-500 dark:text-slate-300">
                  Enter your Staff Management PIN to view, add, or modify staff numbers and role permissions for{" "}
                  <strong>{activeBiz.name}</strong>.
                </p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setPinPromptValue("");
                  setPinPrompt({
                    pinType: "staff",
                    title: "Staff & Security PIN",
                    subtitle: "Enter your Staff Management PIN to unlock team members & role permissions.",
                    onVerified: () => setStaffTabUnlocked(true),
                  });
                }}
                className="px-5 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-600 text-slate-950 text-xs font-extrabold cursor-pointer"
              >
                Unlock Staff &amp; Roles
              </button>
            </div>
          ) : (
            <section className="w-full min-w-0 bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 shadow-xs p-4 sm:p-6 space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-base sm:text-lg font-extrabold text-gray-900 dark:text-white">
                    Staff Recognition, Roles &amp; Security PINs
                  </h2>
                  <p className="text-xs text-gray-500 dark:text-slate-300 mt-0.5">
                    Registered staff are greeted by first name on WhatsApp and get internal insights permitted by their role. Customers only see product prices and availability.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={syncingLiveStaff || !hasStoreFeature("feature_live_api_plug") || !hasStoreFeature("feature_staff_roles")}
                    title={!hasStoreFeature("feature_live_api_plug") ? "Live API Staff Sync requires a higher WhatsFlow plan" : undefined}
                    onClick={() => {
                      if (!staffBranchesUrlInput.trim() && !staffApiUrlInput.trim()) {
                        setShowStaffSyncBar(true);
                        return;
                      }
                      void handleSyncLiveFacilitiesAndStaff(false);
                    }}
                    className="px-3.5 py-2 rounded-xl text-xs font-bold cursor-pointer bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 transition"
                  >
                    <ButtonLoader busy={syncingLiveStaff} busyText="Syncing..." idleText="Sync Facilities & Staff" />
                  </button>
                  <button
                    type="button"
                    disabled={!hasStoreFeature("feature_live_api_plug") || !hasStoreFeature("feature_staff_roles")}
                    onClick={() => setShowStaffSyncBar((v) => !v)}
                    className={`px-3.5 py-2 rounded-xl text-xs font-bold cursor-pointer border transition disabled:opacity-50 ${
                      showStaffSyncBar
                        ? "bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-200 border-indigo-300 dark:border-indigo-500/60"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-800 dark:text-white border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-700"
                    }`}
                  >
                    Live API URLs
                  </button>
                  <button
                    type="button"
                    disabled={!hasStoreFeature("feature_staff_roles")}
                    title={!hasStoreFeature("feature_staff_roles") ? "Staff Management & Role Permissions require a higher WhatsFlow plan" : undefined}
                    onClick={() => {
                      setEditingStaffId(null);
                      setEditStaffFacilityAnchor(null);
                      setStaffNameInput("");
                      setStaffPhoneInput("");
                      setStaffBranchInput("");
                      setStaffRoleInput("cashier");
                      setStaffPanelMode(staffPanelMode === "add" ? "list" : "add");
                    }}
                    className={`px-3.5 py-2 rounded-xl text-xs font-bold cursor-pointer transition disabled:opacity-50 ${
                      staffPanelMode === "add"
                        ? "bg-emerald-700 text-white"
                        : "bg-emerald-600 hover:bg-emerald-700 text-white"
                    }`}
                  >
                    {hasStoreFeature("feature_staff_roles") ? "+ Add New Staff" : "Add Staff (Upgrade Plan)"}
                  </button>
                  <button
                    type="button"
                    disabled={!hasStoreFeature("feature_staff_roles")}
                    onClick={() => setStaffPanelMode(staffPanelMode === "roles" ? "list" : "roles")}
                    className={`px-3.5 py-2 rounded-xl text-xs font-bold cursor-pointer border transition disabled:opacity-50 ${
                      staffPanelMode === "roles"
                        ? "bg-sky-600 text-white border-sky-600"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-800 dark:text-white border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-700"
                    }`}
                  >
                    Role Permissions
                  </button>
                  <button
                    type="button"
                    onClick={() => setStaffPanelMode(staffPanelMode === "pins" ? "list" : "pins")}
                    className={`px-3.5 py-2 rounded-xl text-xs font-bold cursor-pointer border transition ${
                      staffPanelMode === "pins"
                        ? "bg-amber-500 text-slate-950 border-amber-500"
                        : "bg-gray-50 dark:bg-slate-800 text-gray-800 dark:text-white border-gray-200 dark:border-slate-700 hover:bg-gray-100 dark:hover:bg-slate-700"
                    }`}
                  >
                    Security PINs
                  </button>
                </div>
              </div>

              {showStaffSyncBar && (
                <div className="rounded-2xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/50 dark:bg-indigo-950/25 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-bold text-gray-900 dark:text-white">
                        Live Database API Sync (Facilities / Warehouses &amp; Staff)
                      </h3>
                      <p className="text-xs text-gray-600 dark:text-slate-300">
                        Connect your website API URLs for branches/warehouses and staff. Syncing automatically imports staff under each facility and creates their roles in Role Permissions.
                      </p>
                    </div>
                  </div>
                  <div className="grid sm:grid-cols-12 gap-3">
                    <div className="sm:col-span-5">
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        Facilities / Branches / Warehouses API URL
                      </label>
                      <input
                        type="url"
                        value={staffBranchesUrlInput}
                        onChange={(e) => setStaffBranchesUrlInput(e.target.value)}
                        placeholder="https://api.yourbusiness.com/branches"
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                    <div className="sm:col-span-5">
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        Staff / Employees API URL
                      </label>
                      <input
                        type="url"
                        value={staffApiUrlInput}
                        onChange={(e) => setStaffApiUrlInput(e.target.value)}
                        placeholder="https://api.yourbusiness.com/staff"
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        Default Dial Code
                      </label>
                      <select
                        value={staffSyncCountryCode}
                        onChange={(e) => setStaffSyncCountryCode(e.target.value)}
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-2 text-xs font-semibold"
                      >
                        <option value="">Auto (from Biz)</option>
                        {COUNTRY_DIAL_CODES.filter((c) => c.code).map((c) => (
                          <option key={c.code} value={c.code}>
                            {c.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={syncingLiveStaff || (!staffBranchesUrlInput.trim() && !staffApiUrlInput.trim())}
                      onClick={() => void handleSyncLiveFacilitiesAndStaff(true)}
                      className="px-4 py-2 rounded-xl text-xs font-extrabold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer"
                    >
                      <ButtonLoader busy={syncingLiveStaff} busyText="Syncing Staff..." idleText="Save URLs & Sync Now" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowStaffSyncBar(false)}
                      className="px-3.5 py-2 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 cursor-pointer"
                    >
                      Close
                    </button>
                  </div>
                </div>
              )}

              {staffPanelMode === "add" && editingStaffId === null && renderStaffEditorForm("Add New Staff Member")}

              {staffPanelMode === "roles" && (() => {
                const defaultRoles = new Set(["owner", "developer", "manager", "inventory_manager", "cashier", "customer"]);
                const allRoleKeys = roleOrder
                  .filter((k) => k in rolePermissions)
                  .concat(Object.keys(rolePermissions).filter((k) => !roleOrder.includes(k)));
                const activeRoleKey = rolePermissions[selectedRoleKey] ? selectedRoleKey : (allRoleKeys[0] || "owner");
                const activePerms = rolePermissions[activeRoleKey] || [];
                const baseFeatures: Array<{
                  key: string;
                  label: string;
                  desc: string;
                  isCustom?: boolean;
                  tableLower?: string;
                  fields?: string[];
                }> = [
                  {
                    key: "view_stock_counts",
                    label: "Inventory, Stock & Capacity",
                    desc: "Allow this role to ask exact remaining unit quantities, capacity/slots, or low-stock alerts.",
                  },
                  {
                    key: "view_daily_sales",
                    label: "Sales, Revenue & Billing",
                    desc: "Allow this role to ask total sales, revenue, invoices, and live payment receipts.",
                  },
                  {
                    key: "view_inbox_stats",
                    label: "Messages, Enquiries & Bookings",
                    desc: "Allow this role to ask how many customer/client messages or open enquiries arrived today.",
                  },
                  {
                    key: "view_customers",
                    label: "Customer / Client / Patient Records",
                    desc: "Allow this role to look up client balances, visit or purchase history, and follow-up info.",
                  },
                  {
                    key: "view_deliveries",
                    label: "Deliveries, Dispatch & Fulfillment",
                    desc: "Allow this role to check live dispatch rider, appointment, or order fulfillment updates.",
                  },
                  {
                    key: "share_owner_name",
                    label: "Share Business Owner's Name",
                    desc: "Allow the AI to share the business owner's personal name when asked by someone with this role.",
                  },
                ];
                const coreCoveredTables = new Set([
                  "products",
                  "inventory",
                  "stock",
                  "branches",
                  "stores",
                  "locations",
                  "sales",
                  "invoices",
                  "orders",
                  "customers",
                  "deliveries",
                ]);
                const schemaMap = new Map(
                  liveTableSchemas.map((t) => [t.name.trim().toLowerCase(), t])
                );
                const configuredTables = (activeBiz?.live_api_sources || [])
                  .filter((src) => src.name && src.name.trim())
                  .map((src) => {
                    const lower = src.name.trim().toLowerCase();
                    const schema = schemaMap.get(lower);
                    return {
                      name: src.name.trim(),
                      lower,
                      description: src.description || schema?.description || "",
                      fields: schema?.fields || [],
                    };
                  });
                const liveTableFeatures: Array<{
                  key: string;
                  label: string;
                  desc: string;
                  isCustom?: boolean;
                  tableLower?: string;
                  fields?: string[];
                }> = configuredTables
                  .filter((t) => activeRoleKey === "customer" || !coreCoveredTables.has(t.lower))
                  .map((t) => ({
                    key: `table:${t.lower}`,
                    label: `Live Table: ${t.name}`,
                    desc: t.description
                      ? `Allow this role to query live '${t.name}' records (${t.description}).`
                      : `Allow this role to query live '${t.name}' records from your connected API.`,
                    tableLower: t.lower,
                    fields: t.fields,
                  }));
                const customPermFeatures: Array<{
                  key: string;
                  label: string;
                  desc: string;
                  isCustom?: boolean;
                  tableLower?: string;
                  fields?: string[];
                }> = customPermissions.map((cp) => ({
                  key: cp.perm_key,
                  label: cp.label,
                  desc: cp.description || `Allow this role to access: ${cp.label}.`,
                  isCustom: true,
                }));
                const customerCoreFeatures: Array<{
                  key: string;
                  label: string;
                  desc: string;
                  isCustom?: boolean;
                  tableLower?: string;
                  fields?: string[];
                }> = [
                  {
                    key: "share_owner_name",
                    label: "Share Business Owner's Name",
                    desc: "Allow the AI to tell regular WhatsApp customers the business owner's personal name when asked.",
                  },
                ];
                const permFeatures = [
                  ...(activeRoleKey === "customer" ? customerCoreFeatures : baseFeatures),
                  ...liveTableFeatures,
                  ...customPermFeatures,
                ];
                return (
                  <div className="rounded-2xl border border-indigo-200/80 dark:border-indigo-500/40 bg-indigo-50/30 dark:bg-slate-800/50 p-4 sm:p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                          Role Feature Toggles &amp; Custom Roles
                        </h3>
                        <p className="text-[11px] text-gray-500 dark:text-slate-300">
                          Select a role below or create a custom role, then flip toggles to control what the AI shares with them.
                        </p>
                      </div>
                      <form onSubmit={handleCreateCustomRole} className="flex items-center gap-2">
                        <input
                          type="text"
                          value={newCustomRoleName}
                          onChange={(e) => setNewCustomRoleName(e.target.value)}
                          placeholder="New custom role (e.g. Accountant)"
                          className="bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                        />
                        <button
                          type="submit"
                          disabled={creatingCustomRole || !newCustomRoleName.trim()}
                          className="px-3 py-1.5 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 cursor-pointer shrink-0"
                        >
                          {creatingCustomRole ? "Adding..." : "+ Custom Role"}
                        </button>
                      </form>
                    </div>

                    {/* Role Selector Cards (Hierarchy + Drag to Rearrange) */}
                    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2.5">
                      {allRoleKeys.map((rKey, idx) => {
                        const isSelected = activeRoleKey === rKey;
                        const isCustomerCard = rKey === "customer";
                        const cardRolePerms = rolePermissions[rKey] || [];
                        const cardFeatureKeys = isCustomerCard
                          ? [
                              ...customerCoreFeatures.map((f) => f.key),
                              ...configuredTables.map((t) => `table:${t.lower}`),
                              ...customPermFeatures.map((f) => f.key),
                            ]
                          : [
                              ...baseFeatures.map((f) => f.key),
                              ...configuredTables
                                .filter((t) => !coreCoveredTables.has(t.lower))
                                .map((t) => `table:${t.lower}`),
                              ...customPermFeatures.map((f) => f.key),
                            ];
                        const permsCount = cardFeatureKeys.filter((k) => cardRolePerms.includes(k)).length;
                        const fieldPillsCount = cardRolePerms.filter((p) => p.toLowerCase().startsWith("field:")).length;
                        const staffCount = staffList.filter((s) => s.role.toLowerCase() === rKey.toLowerCase()).length;
                        const isCustom = !defaultRoles.has(rKey);
                        return (
                          <div
                            key={rKey}
                            draggable
                            onDragStart={() => setDraggedRoleKey(rKey)}
                            onDragOver={(e) => e.preventDefault()}
                            onDrop={() => {
                              if (!draggedRoleKey || draggedRoleKey === rKey) return;
                              setRoleOrder((prev) => {
                                const list = prev.filter((k) => k in rolePermissions);
                                for (const k of Object.keys(rolePermissions)) {
                                  if (!list.includes(k)) list.push(k);
                                }
                                const fromIdx = list.indexOf(draggedRoleKey);
                                const toIdx = list.indexOf(rKey);
                                if (fromIdx < 0 || toIdx < 0) return list;
                                const next = [...list];
                                const [moved] = next.splice(fromIdx, 1);
                                next.splice(toIdx, 0, moved);
                                return next;
                              });
                              setDraggedRoleKey(null);
                            }}
                            onDragEnd={() => setDraggedRoleKey(null)}
                            onClick={() => setSelectedRoleKey(rKey)}
                            className={`p-3 rounded-xl border text-left transition-all cursor-grab active:cursor-grabbing relative ${
                              draggedRoleKey === rKey ? "opacity-50 scale-[0.98]" : ""
                            } ${
                              isSelected
                                ? "border-indigo-600 bg-white dark:bg-slate-900 ring-2 ring-indigo-500/20 shadow-xs"
                                : "border-gray-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:border-gray-300"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-1 mb-1.5">
                              <span className="text-xs font-extrabold capitalize text-gray-900 dark:text-white truncate flex items-center gap-1">
                                <span className="text-[10px] text-gray-400 select-none" title="Drag to rearrange">
                                  #{idx + 1}
                                </span>
                                <span className="truncate">{rKey.replace(/_/g, " ")}</span>
                              </span>
                              <span
                                className={`text-[10px] font-bold px-2 py-0.5 rounded-full shrink-0 ${
                                  isSelected
                                    ? "bg-indigo-600 text-white"
                                    : "bg-gray-200 dark:bg-slate-700 text-gray-700 dark:text-slate-200"
                                }`}
                              >
                                {isCustomerCard ? `${conversations.length} chats` : `${staffCount} staff`}
                              </span>
                            </div>
                            <div className="flex items-center justify-between gap-2 text-[11px] text-gray-500 dark:text-slate-300">
                              <span>
                                {permsCount}/{cardFeatureKeys.length} enabled
                                {fieldPillsCount > 0 ? ` · ${fieldPillsCount} fields` : ""}
                              </span>
                              {isCustom && (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    void handleDeleteCustomRole(rKey);
                                  }}
                                  className="text-rose-600 dark:text-rose-400 hover:underline font-semibold cursor-pointer"
                                >
                                  Delete
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* Selected Role Action Bar & Role AI Tone */}
                    <div className="flex flex-wrap items-center justify-between gap-2.5 bg-white dark:bg-slate-900 rounded-xl border border-gray-200 dark:border-slate-700 px-3.5 py-2.5">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <span className="text-xs font-bold text-gray-800 dark:text-white capitalize">
                          Configuring: <span className="text-indigo-600 dark:text-indigo-400">{activeRoleKey.replace(/_/g, " ")}</span>
                        </span>
                        <select
                          aria-label="AI Tone for this role"
                          value={
                            roleTones[activeRoleKey] ||
                            (activeRoleKey === "developer" ? "developer_technical" : "friendly_lagos")
                          }
                          onChange={(e) =>
                            setRoleTones((prev) => ({ ...prev, [activeRoleKey]: e.target.value as AiTone }))
                          }
                          className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-lg px-2.5 py-1 text-[11px] font-semibold focus:outline-none focus:ring-2 focus:ring-indigo-500"
                        >
                          {activeRoleKey === "developer" && (
                            <option value="developer_technical">
                              Tone: Developer / Technical (API &amp; Schema)
                            </option>
                          )}
                          <option value="playful">Tone: Funny &amp; Playful</option>
                          <option value="informal">Tone: Casual &amp; Informal</option>
                          <option value="friendly_lagos">Tone: Warm &amp; Friendly (Default)</option>
                          <option value="concise">Tone: Short &amp; Concise</option>
                          <option value="luxury">Tone: Luxury Concierge</option>
                          <option value="formal">Tone: Formal / Corporate</option>
                        </select>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            const roleTitle = activeRoleKey.replace(/_/g, " ");
                            confirmAction({
                              title: `Enable All Permissions for ${roleTitle}?`,
                              message: `Turn ON every permission toggle for ${roleTitle}? Click "Save Role Toggles" afterward to apply.`,
                              confirmLabel: "Yes, Enable All",
                              cancelLabel: "Cancel",
                              variant: "emerald",
                              onConfirm: () => {
                                setRolePermissions((prev) => ({
                                  ...prev,
                                  [activeRoleKey]: permFeatures.map((f) => f.key),
                                }));
                              },
                            });
                          }}
                          className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-500/30 cursor-pointer"
                        >
                          Enable All
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const roleTitle = activeRoleKey.replace(/_/g, " ");
                            confirmAction({
                              title: `Disable All Permissions for ${roleTitle}?`,
                              message: `Turn OFF all permission toggles for ${roleTitle}? Click "Save Role Toggles" afterward to apply.`,
                              confirmLabel: "Yes, Disable All",
                              cancelLabel: "Cancel",
                              variant: "danger",
                              onConfirm: () => {
                                setRolePermissions((prev) => ({
                                  ...prev,
                                  [activeRoleKey]: [],
                                }));
                              },
                            });
                          }}
                          className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-rose-50 dark:bg-rose-950/50 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-500/30 cursor-pointer"
                        >
                          Disable All
                        </button>
                        <button
                          type="button"
                          disabled={savingRolePerm === activeRoleKey}
                          onClick={() => void handleSaveRolePermissions(activeRoleKey, activePerms)}
                          className="px-3.5 py-1 rounded-lg text-[11px] font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-60 cursor-pointer"
                        >
                          <ButtonLoader
                            busy={savingRolePerm === activeRoleKey}
                            busyText="Saving Toggles..."
                            idleText="Save Role Toggles"
                          />
                        </button>
                      </div>
                    </div>

                    {/* Add Custom Permission for this business */}
                    <form
                      onSubmit={handleCreateCustomPermission}
                      className="flex flex-wrap items-center gap-2 bg-white/80 dark:bg-slate-900/80 border border-dashed border-indigo-300 dark:border-indigo-500/40 rounded-xl px-3 py-2"
                    >
                      <input
                        type="text"
                        value={newCustomPermLabel}
                        onChange={(e) => setNewCustomPermLabel(e.target.value)}
                        placeholder="Add custom permission (e.g. View Lab Results, Approve Discounts)"
                        className="flex-1 min-w-[180px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-lg px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      <input
                        type="text"
                        value={newCustomPermDesc}
                        onChange={(e) => setNewCustomPermDesc(e.target.value)}
                        placeholder="Short description (optional)"
                        className="flex-1 min-w-[160px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-lg px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      <button
                        type="submit"
                        disabled={creatingCustomPerm || newCustomPermLabel.trim().length < 2}
                        className="px-3 py-1.5 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer shrink-0"
                      >
                        <ButtonLoader busy={creatingCustomPerm} busyText="Adding..." idleText="+ Custom Permission" />
                      </button>
                    </form>

                    {/* Granular Toggle Switches */}
                    <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50/70 dark:bg-emerald-950/30 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
                      <p className="text-[11px] font-semibold text-emerald-900 dark:text-emerald-200">
                        {activeRoleKey === "customer"
                          ? "Customer Chat Permissions: Control which live tables and exact fields the AI can discuss with regular WhatsApp customers."
                          : "Staff Role & Table Field Permissions: Toggle broad capabilities and individual live database fields for this role."}
                      </p>
                      <button
                        type="button"
                        onClick={() => selectedBizId && void loadLiveTableSchemas(selectedBizId)}
                        disabled={loadingLiveSchemas}
                        className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer shrink-0"
                      >
                        <ButtonLoader busy={loadingLiveSchemas} busyText="Scanning fields..." idleText="Refresh Table Fields" />
                      </button>
                    </div>
                    <div className="space-y-2">
                      {permFeatures.map((feat) => {
                        const enabled = activePerms.includes(feat.key);
                        const tableFields = feat.fields || [];
                        return (
                          <div
                            key={feat.key}
                            onClick={() => {
                              const next = enabled
                                ? activePerms.filter((p) => p !== feat.key)
                                : [...activePerms, feat.key];
                              setRolePermissions((prev) => ({ ...prev, [activeRoleKey]: next }));
                            }}
                            className="bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-3 cursor-pointer hover:border-indigo-300 transition space-y-2.5"
                          >
                            <div className="flex items-center justify-between gap-4">
                              <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                  <p className="text-xs sm:text-sm font-bold text-gray-900 dark:text-white">
                                    {feat.label}
                                  </p>
                                  {feat.isCustom && (
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        void handleDeleteCustomPermission(feat.key, feat.label);
                                      }}
                                      className="text-[10px] font-bold text-rose-600 dark:text-rose-400 hover:underline cursor-pointer"
                                    >
                                      Delete
                                    </button>
                                  )}
                                </div>
                                <p className="text-[11px] text-gray-500 dark:text-slate-300 mt-0.5">{feat.desc}</p>
                              </div>
                              <button
                                type="button"
                                role="switch"
                                aria-checked={enabled}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  const next = enabled
                                    ? activePerms.filter((p) => p !== feat.key)
                                    : [...activePerms, feat.key];
                                  setRolePermissions((prev) => ({ ...prev, [activeRoleKey]: next }));
                                }}
                                className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
                                  enabled ? "bg-emerald-600" : "bg-gray-300 dark:bg-slate-600"
                                }`}
                              >
                                <span
                                  className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                                    enabled ? "translate-x-6" : "translate-x-1"
                                  }`}
                                />
                              </button>
                            </div>
                            {enabled && feat.tableLower && tableFields.length > 0 && (
                              <details
                                onClick={(e) => e.stopPropagation()}
                                className="pt-2 border-t border-gray-100 dark:border-slate-800"
                              >
                                <summary className="cursor-pointer flex flex-wrap items-center justify-between gap-2 mb-1.5 list-none">
                                  <span className="text-[10px] font-bold uppercase tracking-wider text-gray-500 dark:text-slate-400">
                                    Allowed Fields ({tableFields.length}) — click to expand / collapse
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        const allKeys = tableFields.map(
                                          (fld) => `field:${feat.tableLower}:${fld.toLowerCase()}`
                                        );
                                        confirmAction({
                                          title: `Mark All Fields for ${feat.label}?`,
                                          message: `Allow all ${tableFields.length} fields of '${feat.tableLower}' for ${activeRoleKey.replace(/_/g, " ")}?`,
                                          confirmLabel: "Yes, Mark All",
                                          cancelLabel: "Cancel",
                                          variant: "emerald",
                                          onConfirm: () => {
                                            setRolePermissions((prev) => ({
                                              ...prev,
                                              [activeRoleKey]: Array.from(
                                                new Set([...(prev[activeRoleKey] || []), ...allKeys])
                                              ),
                                            }));
                                          },
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-500/30 cursor-pointer"
                                    >
                                      Mark All
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        confirmAction({
                                          title: `Clear All Fields for ${feat.label}?`,
                                          message: `Clear all selected field pills for '${feat.tableLower}' on ${activeRoleKey.replace(/_/g, " ")} (reverts to smart defaults)?`,
                                          confirmLabel: "Yes, Clear All",
                                          cancelLabel: "Cancel",
                                          variant: "warning",
                                          onConfirm: () => {
                                            const prefix = `field:${feat.tableLower}:`;
                                            setRolePermissions((prev) => ({
                                              ...prev,
                                              [activeRoleKey]: (prev[activeRoleKey] || []).filter(
                                                (p) => !p.toLowerCase().startsWith(prefix)
                                              ),
                                            }));
                                          },
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-500/30 cursor-pointer"
                                    >
                                      Disable All
                                    </button>
                                  </div>
                                </summary>
                                <div className="flex flex-wrap gap-1.5 mt-1.5">
                                  {tableFields.map((fld) => {
                                    const fKey = `field:${feat.tableLower}:${fld.toLowerCase()}`;
                                    const fEnabled = activePerms.includes(fKey);
                                    return (
                                      <button
                                        key={fKey}
                                        type="button"
                                        onClick={() => {
                                          const next = fEnabled
                                            ? activePerms.filter((p) => p !== fKey)
                                            : [...activePerms, fKey];
                                          setRolePermissions((prev) => ({ ...prev, [activeRoleKey]: next }));
                                        }}
                                        className={`px-2 py-0.5 rounded-md text-[11px] font-mono font-semibold border cursor-pointer transition ${
                                          fEnabled
                                            ? "bg-emerald-600 text-white border-emerald-600"
                                            : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-slate-300 border-gray-200 dark:border-slate-700 hover:border-indigo-400"
                                        }`}
                                      >
                                        {fld}
                                      </button>
                                    );
                                  })}
                                </div>
                              </details>
                            )}
                          </div>
                        );
                      })}
                    </div>

                    {activeRoleKey !== "customer" &&
                      configuredTables.some((t) => coreCoveredTables.has(t.lower) && t.fields.length > 0) && (
                        <details className="rounded-xl border border-gray-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/60 p-3.5">
                          <summary className="cursor-pointer text-xs font-extrabold uppercase tracking-wider text-gray-700 dark:text-slate-200 flex items-center justify-between">
                            <span>
                              Field-Level Controls for Live Store Tables (
                              {configuredTables.filter((t) => coreCoveredTables.has(t.lower) && t.fields.length > 0).length}
                              )
                            </span>
                            <span className="text-[11px] font-normal normal-case text-gray-500 dark:text-slate-400">
                              Click to expand / collapse
                            </span>
                          </summary>
                          <div className="mt-3 space-y-2">
                            {configuredTables
                              .filter((t) => coreCoveredTables.has(t.lower) && t.fields.length > 0)
                              .map((t) => (
                              <div
                                key={`staff-fields-${t.lower}`}
                                className="bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-4 py-3 space-y-2"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div>
                                    <p className="text-xs font-bold text-gray-900 dark:text-white">
                                      Table Fields: {t.name}
                                    </p>
                                    <p className="text-[10px] text-gray-500 dark:text-slate-400">
                                      Leave all unselected to allow all fields when this role has access.
                                    </p>
                                  </div>
                                  <div className="flex items-center gap-1.5">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        const allKeys = t.fields.map(
                                          (fld) => `field:${t.lower}:${fld.toLowerCase()}`
                                        );
                                        confirmAction({
                                          title: `Mark All Fields for ${t.name}?`,
                                          message: `Allow all ${t.fields.length} fields of '${t.name}' for ${activeRoleKey.replace(/_/g, " ")}?`,
                                          confirmLabel: "Yes, Mark All",
                                          cancelLabel: "Cancel",
                                          variant: "emerald",
                                          onConfirm: () => {
                                            setRolePermissions((prev) => ({
                                              ...prev,
                                              [activeRoleKey]: Array.from(
                                                new Set([...(prev[activeRoleKey] || []), ...allKeys])
                                              ),
                                            }));
                                          },
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-500/30 cursor-pointer"
                                    >
                                      Mark All
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        confirmAction({
                                          title: `Disable All Field Pills for ${t.name}?`,
                                          message: `Clear all selected field pills for '${t.name}' on ${activeRoleKey.replace(/_/g, " ")}?`,
                                          confirmLabel: "Yes, Disable All",
                                          cancelLabel: "Cancel",
                                          variant: "warning",
                                          onConfirm: () => {
                                            const prefix = `field:${t.lower}:`;
                                            setRolePermissions((prev) => ({
                                              ...prev,
                                              [activeRoleKey]: (prev[activeRoleKey] || []).filter(
                                                (p) => !p.toLowerCase().startsWith(prefix)
                                              ),
                                            }));
                                          },
                                        });
                                      }}
                                      className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-500/30 cursor-pointer"
                                    >
                                      Disable All
                                    </button>
                                  </div>
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                  {t.fields.map((fld) => {
                                    const fKey = `field:${t.lower}:${fld.toLowerCase()}`;
                                    const fEnabled = activePerms.includes(fKey);
                                    return (
                                      <button
                                        key={fKey}
                                        type="button"
                                        onClick={() => {
                                          const next = fEnabled
                                            ? activePerms.filter((p) => p !== fKey)
                                            : [...activePerms, fKey];
                                          setRolePermissions((prev) => ({ ...prev, [activeRoleKey]: next }));
                                        }}
                                        className={`px-2 py-0.5 rounded-md text-[11px] font-mono font-semibold border cursor-pointer transition ${
                                          fEnabled
                                            ? "bg-emerald-600 text-white border-emerald-600"
                                            : "bg-gray-50 dark:bg-slate-800 text-gray-700 dark:text-slate-300 border-gray-200 dark:border-slate-700 hover:border-indigo-400"
                                        }`}
                                      >
                                        {fld}
                                      </button>
                                    );
                                  })}
                                </div>
                              </div>
                            ))}
                          </div>
                        </details>
                      )}
                  </div>
                );
              })()}

              {staffPanelMode === "pins" && (
                <form
                  onSubmit={handleUpdateSecurityPin}
                  className="rounded-2xl border border-amber-200 dark:border-amber-500/40 bg-amber-50/50 dark:bg-amber-950/25 p-4 space-y-3"
                >
                  <div>
                    <h3 className="text-sm font-bold text-gray-900 dark:text-white">
                      Manage Security PINs (Staff &amp; Developer Protection)
                    </h3>
                    <p className="text-[11px] text-gray-600 dark:text-slate-300">
                      Staff PIN locks this Staff &amp; Roles tab. Developer PIN locks Meta WhatsApp Phone Number ID and Live Database API endpoints against accidental edits.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2 text-[11px] font-bold">
                    <span className={`px-2.5 py-1 rounded-full ${activeBiz?.has_staff_pin ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/50 dark:text-emerald-200" : "bg-gray-200 text-gray-700 dark:bg-slate-800 dark:text-slate-300"}`}>
                      Staff PIN: {activeBiz?.has_staff_pin ? "Active" : "Not Set"}
                    </span>
                    <span className={`px-2.5 py-1 rounded-full ${activeBiz?.has_developer_pin ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/50 dark:text-emerald-200" : "bg-gray-200 text-gray-700 dark:bg-slate-800 dark:text-slate-300"}`}>
                      Developer PIN: {activeBiz?.has_developer_pin ? "Active" : "Not Set"}
                    </span>
                  </div>
                  <div className="grid sm:grid-cols-3 gap-3">
                    <div>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        Which PIN?
                      </label>
                      <select
                        value={pinTypeEdit}
                        onChange={(e) => setPinTypeEdit(e.target.value as "staff" | "developer")}
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-semibold"
                      >
                        <option value="staff">Staff Management PIN</option>
                        <option value="developer">Developer Config PIN</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        Current PIN (if already set)
                      </label>
                      <PasswordInput
                        preventAutofill
                        value={currentPinInput}
                        onChange={(e) => setCurrentPinInput(e.target.value)}
                        placeholder="Current PIN..."
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                        New PIN (min 4 chars, or blank to clear)
                      </label>
                      <PasswordInput
                        preventAutofill
                        value={newPinInput}
                        onChange={(e) => setNewPinInput(e.target.value)}
                        placeholder="New PIN..."
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs"
                      />
                    </div>
                  </div>
                  <button
                    type="submit"
                    disabled={savingPin}
                    className="px-4 py-2 rounded-xl text-xs font-extrabold bg-amber-500 hover:bg-amber-600 text-slate-950 disabled:opacity-60 cursor-pointer"
                  >
                    <ButtonLoader busy={savingPin} busyText="Updating PIN..." idleText="Save PIN" />
                  </button>
                </form>
              )}

              {!isDemoSandbox && selectedBizId > 0 && (
                !hasStoreFeature("feature_store_otp_linking") ? (
                  <div className="rounded-2xl border border-amber-200 dark:border-amber-800/50 bg-amber-50/60 dark:bg-amber-950/20 p-4 text-xs font-semibold text-amber-900 dark:text-amber-200">
                    Store Verification OTP Linking across emails &amp; Business accounts is available on higher WhatsFlow plans ({activeBiz?.subscription_plan_name || "Current Plan"}).
                  </div>
                ) : (
                <div className="rounded-2xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/50 dark:bg-indigo-950/20 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-xs font-extrabold uppercase tracking-wide text-indigo-900 dark:text-indigo-200">
                        Store Verification OTP (Link &amp; Unlink Across Accounts)
                      </h3>
                      <p className="text-[11px] text-gray-600 dark:text-slate-300 mt-0.5">
                        One-time 6-digit code valid for {passkeyMeta.ttlMinutes} min. Use it to link or unlink this store across different emails or Business Owner accounts.
                      </p>
                      {passkeyMeta.expiresAt && storePasskey && (
                        <p className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 mt-0.5 font-mono">
                          Expires in{" "}
                          {otpRemainingSec >= 3600
                            ? `${Math.floor(otpRemainingSec / 3600)}:${String(Math.floor((otpRemainingSec % 3600) / 60)).padStart(2, "0")}:${String(otpRemainingSec % 60).padStart(2, "0")}`
                            : `${String(Math.floor(otpRemainingSec / 60)).padStart(2, "0")}:${String(otpRemainingSec % 60).padStart(2, "0")}`}
                        </p>
                      )}
                      {passkeyMeta.isExpired && !storePasskey && (
                        <p className="text-[11px] font-bold text-amber-700 dark:text-amber-300 mt-0.5">
                          Previous OTP expired. Generate a fresh 6-digit OTP when needed.
                        </p>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => void loadStorePasskey(selectedBizId)}
                      disabled={loadingPasskey}
                      className="px-3 py-1.5 rounded-lg bg-white dark:bg-slate-900 border border-indigo-200 dark:border-indigo-700/60 text-indigo-700 dark:text-indigo-200 text-[11px] font-bold cursor-pointer"
                    >
                      {loadingPasskey ? "Loading..." : storePasskey ? "Refresh OTP" : "Check OTP"}
                    </button>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="px-3 py-2 rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 font-mono text-xs font-bold text-gray-900 dark:text-white min-w-[170px]">
                      {storePasskey ? (revealPasskey ? storePasskey : "••••••") : "No active OTP"}
                    </div>
                    {storePasskey && (
                      <>
                        <button
                          type="button"
                          onClick={() => setRevealPasskey((v) => !v)}
                          className="px-3 py-2 rounded-xl bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700 text-xs font-bold cursor-pointer"
                        >
                          {revealPasskey ? "Hide" : "Reveal"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            if (typeof navigator !== "undefined" && navigator.clipboard) {
                              void navigator.clipboard.writeText(storePasskey);
                              notify("Store OTP copied.", "Copied");
                            }
                          }}
                          className="px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
                        >
                          Copy OTP
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      disabled={generatingPasskey}
                      onClick={() => void handleGenerateStorePasskey()}
                      className="px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold cursor-pointer disabled:opacity-60"
                    >
                      <ButtonLoader
                        busy={generatingPasskey}
                        busyText="Generating..."
                        idleText={storePasskey ? "New 6-Digit OTP" : "Generate 6-Digit OTP"}
                      />
                    </button>
                  </div>
                </div>
                )
              )}

              {(liveFacilities.length > 0 || staffList.some((s) => (s.branch_name || "").trim() !== "")) && (() => {
                const facilityMap = new Map<string, { meta?: LiveFacility; staff: StaffMember[] }>();
                for (const fac of liveFacilities) {
                  const key = fac.name.trim().toLowerCase();
                  if (!facilityMap.has(key)) {
                    facilityMap.set(key, { meta: fac, staff: [] });
                  }
                }
                for (const st of staffList) {
                  const bName = (st.branch_name || "").trim();
                  if (!bName) continue;
                  const key = bName.toLowerCase();
                  const entry = facilityMap.get(key) || { meta: { name: bName, type: "branch" }, staff: [] };
                  entry.staff.push(st);
                  facilityMap.set(key, entry);
                }
                const groupedFacilities = Array.from(facilityMap.values());
                return (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-xs font-bold uppercase tracking-wide text-indigo-600 dark:text-indigo-300">
                        Website Facilities, Warehouses &amp; Assigned Staff ({groupedFacilities.length})
                      </h3>
                    </div>
                    <div className="grid sm:grid-cols-2 gap-2.5">
                      {groupedFacilities.map(({ meta, staff: facStaff }) => {
                        const facName = meta?.name || "Facility";
                        return (
                          <div
                            key={facName}
                            className="rounded-xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/40 dark:bg-indigo-950/20 p-3 space-y-2"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="font-bold text-sm text-gray-900 dark:text-white truncate">
                                    {facName}
                                  </span>
                                  {meta?.type && (
                                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-900/60 dark:text-indigo-200">
                                      {meta.type}
                                    </span>
                                  )}
                                  {meta?.is_main && (
                                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200">
                                      Main
                                    </span>
                                  )}
                                </div>
                                {(meta?.location || meta?.phone) && (
                                  <p className="text-[11px] text-gray-500 dark:text-slate-300 mt-0.5 truncate">
                                    {[meta?.location, meta?.phone].filter(Boolean).join(" • ")}
                                  </p>
                                )}
                              </div>
                              <span className="text-[11px] font-bold text-indigo-700 dark:text-indigo-300 shrink-0">
                                {facStaff.length} staff
                              </span>
                            </div>
                            {facStaff.length === 0 ? (
                              <p className="text-[11px] italic text-gray-500 dark:text-slate-400">
                                No staff assigned to this facility yet.
                              </p>
                            ) : (
                              <div className="flex flex-wrap gap-1.5">
                                {facStaff.map((st) => (
                                  <button
                                    key={st.id}
                                    type="button"
                                    onClick={() => openEditStaffForm(st, facName)}
                                    title="Click to edit this staff member"
                                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border cursor-pointer transition ${
                                      editingStaffId === st.id && editStaffFacilityAnchor === facName
                                        ? "bg-emerald-600 text-white border-emerald-600"
                                        : "bg-white dark:bg-slate-900 border-indigo-100 dark:border-slate-700 text-gray-800 dark:text-slate-200 hover:border-emerald-400"
                                    }`}
                                  >
                                    <span>{st.full_name}</span>
                                    <span className="px-1.5 py-0.5 rounded text-[9px] font-bold uppercase bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200">
                                      {st.role.replace(/_/g, " ")}
                                    </span>
                                  </button>
                                ))}
                              </div>
                            )}
                            {editingStaffId !== null && editStaffFacilityAnchor === facName && (
                              <div className="pt-2 border-t border-indigo-200 dark:border-indigo-500/40">
                                {renderStaffEditorForm(`Editing ${staffNameInput || "Staff Member"}`, true)}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })()}

              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase tracking-wide text-gray-500 dark:text-slate-300">
                    Registered Staff ({filteredStaff.length} of {staffList.length})
                  </h3>
                  <div className="flex items-center gap-2">
                    <SectionSyncBadge busy={(loadingBusinesses || loadingStaff) && staffList.length > 0} label="Syncing staff..." />
                    <button
                      type="button"
                      disabled={!hasStoreFeature("feature_data_exports") || filteredStaff.length === 0}
                      title={!hasStoreFeature("feature_data_exports") ? "Upgrade your WhatsFlow plan to export staff" : undefined}
                      onClick={() =>
                        setExportDataset({
                          title: `${activeBiz?.name || "Store"} — Registered Staff`,
                          filenameBase: `whatsflow_staff_biz_${selectedBizId}`,
                          sheetName: "Staff Directory",
                          rows: filteredStaff,
                          columns: [
                            { header: "Full Name", accessor: (s: StaffMember) => s.full_name, width: 20 },
                            { header: "Phone", accessor: (s: StaffMember) => s.phone, width: 15 },
                            { header: "Role", accessor: (s: StaffMember) => s.role, width: 14 },
                            { header: "Branch", accessor: (s: StaffMember) => s.branch_name || "", width: 18 },
                            { header: "Added At", accessor: (s: StaffMember) => formatDateTime(s.created_at), width: 18 },
                          ],
                        })
                      }
                      className="px-3 py-1.5 text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl disabled:opacity-40 cursor-pointer"
                    >
                      {hasStoreFeature("feature_data_exports") ? "Export" : "Export (Locked)"}
                    </button>
                  </div>
                </div>
                {staffList.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="text"
                      value={staffSearch}
                      onChange={(e) => {
                        setStaffSearch(e.target.value);
                        setStaffPage(1);
                      }}
                      placeholder="Search staff name, phone, branch..."
                      className="flex-1 min-w-[180px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-1.5 text-xs"
                    />
                    <select
                      value={staffRoleFilter}
                      onChange={(e) => {
                        setStaffRoleFilter(e.target.value);
                        setStaffPage(1);
                      }}
                      aria-label="Filter staff by role"
                      className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-1.5 text-xs font-semibold capitalize"
                    >
                      <option value="all">All Roles ({staffList.length})</option>
                      {Array.from(new Set(staffList.map((s) => (s.role || "staff").toLowerCase()))).map((rk) => (
                        <option key={rk} value={rk}>
                          {rk.replace(/_/g, " ")}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                {(loadingBusinesses || loadingStaff) && staffList.length === 0 ? (
                  <CardGridSkeleton count={2} label="Loading team members..." />
                ) : filteredStaff.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 p-6 text-center text-xs text-gray-500 dark:text-slate-300">
                    {staffList.length === 0 ? (
                      <>
                        No staff added yet. Click <strong>+ Add New Staff</strong> above so the AI recognizes your team on WhatsApp.
                      </>
                    ) : (
                      "No staff members match your current search or role filter."
                    )}
                  </div>
                ) : (
                  <>
                    <div className="grid sm:grid-cols-2 gap-2.5">
                      {paginatedStaff.map((s) => (
                      <div
                        key={s.id}
                        className={`rounded-xl border p-3 transition ${
                          editingStaffId === s.id && editStaffFacilityAnchor === null
                            ? "sm:col-span-2 border-emerald-400 dark:border-emerald-500/60 bg-emerald-50/40 dark:bg-emerald-950/25 space-y-3"
                            : "border-gray-200 dark:border-slate-700 bg-gray-50/70 dark:bg-slate-800/60 flex items-center justify-between gap-3"
                        }`}
                      >
                        {editingStaffId === s.id && editStaffFacilityAnchor === null ? (
                          renderStaffEditorForm(`Editing ${s.full_name}`, true)
                        ) : (
                        <>
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-bold text-sm text-gray-900 dark:text-white truncate">
                              {s.full_name}
                            </span>
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200">
                              {s.role.replace(/_/g, " ")}
                            </span>
                            {s.branch_name && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800 dark:bg-indigo-900/60 dark:text-indigo-200">
                                {s.branch_name}
                              </span>
                            )}
                          </div>
                          <p className="text-xs font-mono text-gray-500 dark:text-slate-300 mt-0.5">
                            {s.phone ? (
                              s.phone
                            ) : (
                              <span className="font-sans italic text-amber-600 dark:text-amber-300">
                                No phone set yet (click Edit to add)
                              </span>
                            )}
                          </p>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            onClick={() => openEditStaffForm(s, null)}
                            className="px-2.5 py-1 rounded-lg text-xs font-semibold bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 text-gray-700 dark:text-slate-200 hover:bg-gray-100 cursor-pointer"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => handleDeleteStaff(s)}
                            className="px-2.5 py-1 rounded-lg text-xs font-semibold bg-rose-50 dark:bg-rose-500/20 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-500/40 hover:bg-rose-100 cursor-pointer"
                          >
                            Delete
                          </button>
                        </div>
                        </>
                        )}
                      </div>
                    ))}
                    </div>
                    {filteredStaff.length > staffPageSize && (
                      <div className="rounded-2xl border border-gray-200 dark:border-slate-700/80 overflow-hidden">
                        <Pagination
                          currentPage={safeStaffPage}
                          totalItems={filteredStaff.length}
                          pageSize={staffPageSize}
                          onPageChange={setStaffPage}
                          onPageSizeChange={(sz) => {
                            setStaffPageSize(sz);
                            setStaffPage(1);
                          }}
                          itemName="staff members"
                        />
                      </div>
                    )}
                  </>
                )}
              </div>
            </section>
          ))}

        {/* TAB 5: AI PERSONALITY SETTINGS + META WHATSAPP & PAYSTACK WEBHOOKS */}
        {activeTab === "connect" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="WhatsApp Cloud API, Tone & Payment Settings"
              description="Phone Number IDs, bank details, and webhook settings are hidden in Public Demo Mode. Unlock Owner Mode to configure live stores."
              features={[
                { title: "Meta Cloud API & Twilio Ready", detail: "HMAC-verified webhooks for real WhatsApp messaging on your dedicated business number." },
                { title: "Flexible Checkout Modes", detail: "Switch between Bank Transfer, Paystack, Flutterwave, Paystack + Transfer, or Pay on Delivery." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : (
          <section className="space-y-5">
            {/* Per-Business AI Personality & Escalation Settings */}
            <form
              onSubmit={handleSaveBusinessSettings}
              autoComplete="off"
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 p-4 sm:p-5 shadow-2xs space-y-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="inline-block text-[11px] font-bold uppercase bg-purple-50 dark:bg-purple-500/20 text-purple-700 dark:text-purple-200 border border-purple-200 dark:border-purple-500/40 px-2.5 py-0.5 rounded-full mb-1">
                    AI Personality, Payments &amp; Escalation
                  </span>
                  <h2 className="font-bold text-base text-gray-900 dark:text-white flex items-center gap-2">
                    <span>Customize AI &amp; Checkout for {activeBiz?.name || "Business"}</span>
                    {(loadingBusinesses || syncingBusiness) && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                        <span className="w-3 h-3 rounded-full border-2 border-emerald-600 border-t-transparent animate-spin" />
                        Fetching settings...
                      </span>
                    )}
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {selectedBizId > 0 && businesses.length > 1 && (
                    <button
                      type="button"
                      onClick={() => setShowUnlinkStoreModal(true)}
                      className="px-3 py-2 rounded-xl bg-rose-50 dark:bg-rose-950/40 hover:bg-rose-100 dark:hover:bg-rose-900/50 text-rose-700 dark:text-rose-200 border border-rose-200 dark:border-rose-700/60 text-xs font-bold cursor-pointer whitespace-nowrap"
                      title="Unlink a linked store using its 6-digit Store OTP"
                    >
                      Unlink Store
                    </button>
                  )}
                  {selectedBizId > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setShowTrashModal(true);
                        void loadTrash(selectedBizId);
                      }}
                      className="px-3 py-2 rounded-xl bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white border border-gray-200 dark:border-slate-700 text-xs font-bold cursor-pointer whitespace-nowrap"
                      title="View & restore deleted messages and orders"
                    >
                      Trash / Deleted Items
                    </button>
                  )}
                  <button
                    type="submit"
                    disabled={savingSettings}
                    className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-bold px-4 py-2 rounded-xl disabled:opacity-60 cursor-pointer"
                  >
                    <ButtonLoader busy={savingSettings} busyText="Saving Settings..." idleText="Save Settings" />
                  </button>
                </div>
              </div>

              {isPartnerStore && activeBiz && (
                <div className="rounded-2xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50/70 dark:bg-emerald-950/30 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-extrabold text-emerald-950 dark:text-emerald-100">
                        Store: {activeBiz.name}
                      </span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/40 text-emerald-800 dark:text-emerald-200">
                        Synced from {partnerBrandName} (Read-Only)
                      </span>
                    </div>
                    <p className="text-[11px] text-emerald-900/80 dark:text-emerald-200/80">
                      Global AI Assistant: <strong>{activeBiz.assistant_name || "Lina"}</strong> (Managed platform-wide by WhatsFlow Super Admin)
                    </p>
                  </div>
                  {settingsStoreCode && (
                    <div className="flex items-center gap-2 shrink-0 bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/40 rounded-xl px-3 py-2">
                      <div>
                        <div className="text-[10px] font-bold uppercase text-gray-500 dark:text-slate-400">
                          Routing Code (#Code)
                        </div>
                        <div className="text-xs font-mono font-black text-emerald-700 dark:text-emerald-300">
                          #{settingsStoreCode}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          void navigator.clipboard?.writeText(`#${settingsStoreCode}`);
                          notify(`Copied #${settingsStoreCode} to clipboard!`, "Copied");
                        }}
                        className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-bold cursor-pointer"
                      >
                        Copy
                      </button>
                    </div>
                  )}
                </div>
              )}

              <div className="grid sm:grid-cols-3 gap-4">
                {!isPartnerStore && (
                  <div>
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                      Business / Store Name
                    </label>
                    <input
                      value={settingsBizName}
                      onChange={(e) => setSettingsBizName(e.target.value)}
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                    {Boolean(settingsStoreCode) && (
                      <div className="mt-2">
                        <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-0.5">
                          Shared WhatsApp Routing Code (#Code - Read Only)
                        </label>
                        <input
                          readOnly
                          disabled
                          value={`#${settingsStoreCode}`}
                          className="w-full bg-gray-100 dark:bg-slate-800/70 border border-gray-200 dark:border-slate-700 text-gray-600 dark:text-slate-300 rounded-xl px-3 py-1.5 text-xs font-mono uppercase cursor-not-allowed"
                        />
                      </div>
                    )}
                  </div>
                )}

                <div>
                  <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                    Industry (Optional)
                  </label>
                  <IndustryCombobox
                    value={settingsBizIndustry}
                    query={settingsIndustryQuery}
                    onChangeValue={setSettingsBizIndustry}
                    onChangeQuery={setSettingsIndustryQuery}
                  />
                </div>

                {!isPartnerStore && (
                  <div>
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                      Business Owner Name *
                    </label>
                    <input
                      value={settingsOwnerName}
                      onChange={(e) => setSettingsOwnerName(e.target.value)}
                      placeholder="e.g. Azeez, Chief, Mrs. Ade"
                      required
                      minLength={2}
                      className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                  </div>
                )}

                <div>
                  <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                    AI Sales Tone {!hasStoreFeature("feature_ai_tone_controls") && <span className="text-amber-700 font-bold">(Upgrade Plan)</span>}
                  </label>
                  <select
                    value={settingsTone}
                    disabled={!hasStoreFeature("feature_ai_tone_controls")}
                    onChange={(e) => setSettingsTone(e.target.value as AiTone)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-50"
                  >
                    <option value="playful">Funny &amp; Playful (Witty &amp; Light)</option>
                    <option value="informal">Casual &amp; Informal (Relaxed Chat)</option>
                    <option value="friendly_lagos">Warm &amp; Friendly (Default / Approachable)</option>
                    <option value="concise">Short &amp; Concise (1 to 2 Quick Sentences)</option>
                    <option value="luxury">Luxury Concierge (High-End Boutique / Real Estate)</option>
                    <option value="formal">Formal / Corporate (Clinics, B2B &amp; Enterprise)</option>
                  </select>
                </div>

                <div>
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100">
                      Human Escalation Phone / WhatsApp ({settingsEscalationEntries.length}/5 max)
                    </label>
                    {settingsEscalationEntries.length < 5 && (
                      <button
                        type="button"
                        onClick={() =>
                          setSettingsEscalationEntries((prev) =>
                            prev.length >= 5 ? prev : [...prev, { dialCode: "+234", local: "" }]
                          )
                        }
                        className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 hover:underline cursor-pointer"
                      >
                        + Add Number
                      </button>
                    )}
                  </div>
                  <div className="space-y-1.5">
                    {settingsEscalationEntries.map((entry, idx) => (
                      <div key={idx} className="flex items-center gap-1.5 min-w-0">
                        <select
                          value={entry.dialCode}
                          onChange={(e) => {
                            const val = e.target.value;
                            setSettingsEscalationEntries((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, dialCode: val } : row))
                            );
                          }}
                          aria-label={`Escalation country dial code ${idx + 1}`}
                          className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2 py-2 text-xs font-semibold focus:outline-none focus:ring-2 focus:ring-emerald-500 shrink-0"
                        >
                          {COUNTRY_DIAL_CODES.map((c) => (
                            <option key={c.label} value={c.code}>
                              {c.label}
                            </option>
                          ))}
                        </select>
                        <input
                          value={entry.local}
                          onChange={(e) => {
                            const val = e.target.value;
                            setSettingsEscalationEntries((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, local: val } : row))
                            );
                          }}
                          placeholder={
                            entry.dialCode
                              ? "Phone number (e.g. 800 000 0000)"
                              : "Full number (e.g. +2348000000000)"
                          }
                          className="flex-1 min-w-0 w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                        />
                        {settingsEscalationEntries.length > 1 && (
                          <button
                            type="button"
                            onClick={() => {
                              const targetLabel = `${entry.dialCode || ""}${entry.local || ""}`.trim() || `Number #${idx + 1}`;
                              confirmAction({
                                title: "Remove Escalation Phone?",
                                message: `Remove "${targetLabel}" from automated WhatsApp escalation alerts? (Remember to save settings afterward.)`,
                                confirmLabel: "Yes, Remove",
                                variant: "warning",
                                onConfirm: () => {
                                  setSettingsEscalationEntries((prev) => prev.filter((_, i) => i !== idx));
                                },
                              });
                            }}
                            aria-label={`Remove escalation phone ${idx + 1}`}
                            className="px-2 py-2 rounded-xl text-xs font-bold text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 border border-rose-200 dark:border-rose-500/30 cursor-pointer shrink-0"
                          >
                            &times;
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                  <p className="text-[11px] text-gray-500 dark:text-slate-300 mt-1">
                    Agent messages all listed WhatsApp numbers automatically when an enabled stage below triggers.
                  </p>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                    Preferred Payment Method
                  </label>
                  <select
                    value={settingsPaymentMode}
                    onChange={(e) => setSettingsPaymentMode(e.target.value as PaymentMode)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  >
                    <option value="bank_transfer">Direct Bank Transfer (No Gateway Needed)</option>
                    <option value="paystack" disabled={!hasStoreFeature("feature_payment_gateways")}>
                      {hasStoreFeature("feature_payment_gateways") ? "Paystack Checkout Link + Auto-Paid Webhook" : "Paystack Checkout (Upgrade Plan)"}
                    </option>
                    <option value="flutterwave" disabled={!hasStoreFeature("feature_payment_gateways")}>
                      {hasStoreFeature("feature_payment_gateways") ? "Flutterwave Checkout Link + Auto-Paid Webhook" : "Flutterwave Checkout (Upgrade Plan)"}
                    </option>
                    <option value="paystack_and_transfer" disabled={!hasStoreFeature("feature_payment_gateways")}>
                      {hasStoreFeature("feature_payment_gateways") ? "Paystack Link + Bank Transfer Fallback" : "Paystack + Transfer (Upgrade Plan)"}
                    </option>
                    <option value="cash_on_delivery">Pay on Delivery (Cash / POS)</option>
                  </select>
                </div>

                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                    Bank Transfer Account Details (Shown to Customers on Transfer Orders)
                  </label>
                  <input
                    type="text"
                    name="bank_transfer_account_details"
                    autoComplete="one-time-code"
                    data-lpignore="true"
                    data-form-type="other"
                    readOnly={!bankInputUnlocked}
                    onFocus={() => setBankInputUnlocked(true)}
                    value={settingsBankDetails}
                    onChange={(e) => setSettingsBankDetails(e.target.value)}
                    placeholder="e.g. Sample Bank | 0123456789 | Business Name Ltd"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                  <div className="mt-1.5">
                    <button
                      type="button"
                      disabled={savingSettings || Boolean(savingSectionKey)}
                      onClick={() =>
                        void saveSettingsPatch({
                          sectionKey: "payment",
                          title: "Payment Details Saved",
                          message: "Payment mode and bank transfer details saved.",
                        })
                      }
                      className="px-3 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-emerald-50 dark:hover:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={savingSectionKey === "payment"} busyText="Saving..." idleText="Save Payment & Bank Details" />
                    </button>
                  </div>
                </div>

                <div className="sm:col-span-3">
                  <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                    Business Overview, Services &amp; Store Address (Always Visible to AI)
                  </label>
                  <textarea
                    rows={3}
                    value={settingsBusinessSummary}
                    onChange={(e) => setSettingsBusinessSummary(e.target.value)}
                    placeholder="Describe what your business does, other services (e.g. repairs, swaps, bulk supply), store address, and opening hours so the AI answers general questions naturally."
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>

                <div className="sm:col-span-3">
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100">Welcome Greeting</label>
                    <span className="text-[11px] text-gray-400 font-mono">{settingsWelcome.length} chars</span>
                  </div>
                  <textarea
                    rows={3}
                    value={settingsWelcome}
                    onChange={(e) => setSettingsWelcome(e.target.value)}
                    placeholder="Welcome to our store! Ask for prices, availability, delivery fees, or place an order anytime."
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3.5 py-2.5 text-sm leading-relaxed resize-y focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                  <p className="text-[11px] text-gray-500 dark:text-slate-200 mt-1">
                    Used to greet first-time WhatsApp customers and set the opening tone for this business.
                  </p>
                  <div className="mt-2">
                    <button
                      type="button"
                      disabled={savingSettings || Boolean(savingSectionKey)}
                      onClick={() =>
                        void saveSettingsPatch({
                          sectionKey: "greeting",
                          title: "Identity & Greeting Saved",
                          message: "AI profile, overview, and welcome greeting saved.",
                        })
                      }
                      className="px-3 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-emerald-50 dark:hover:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-slate-200 dark:border-slate-700 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={savingSectionKey === "greeting"} busyText="Saving..." idleText="Save Identity, Overview & Greeting" />
                    </button>
                  </div>
                </div>
              </div>

              <div className="rounded-xl border border-gray-200 dark:border-slate-700/80 bg-gray-50/70 dark:bg-slate-800/50 p-3.5 space-y-2.5">
                <div>
                  <p className="text-xs font-bold text-gray-900 dark:text-white">
                    Escalation Trigger Stages (Auto-Notify Escalation WhatsApp)
                  </p>
                  <p className="text-[11px] text-gray-500 dark:text-slate-300">
                    Choose when WhatsFlow AI should message your escalation phone number with a customer alert.
                  </p>
                </div>
                <div className="grid sm:grid-cols-2 gap-2">
                  {ESCALATION_STAGE_OPTIONS.map((opt) => {
                    const checked = settingsEscalationStages.includes(opt.key);
                    return (
                      <label
                        key={opt.key}
                        className={`flex items-start gap-2.5 p-2.5 rounded-xl border text-xs cursor-pointer transition ${
                          checked
                            ? "bg-emerald-50/80 dark:bg-emerald-500/15 border-emerald-300 dark:border-emerald-500/40"
                            : "bg-white dark:bg-slate-900 border-gray-200 dark:border-slate-700"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setSettingsEscalationStages((prev) => [...prev, opt.key]);
                            } else {
                              setSettingsEscalationStages((prev) => prev.filter((k) => k !== opt.key));
                            }
                          }}
                          className="mt-0.5 accent-emerald-600 rounded cursor-pointer"
                        />
                        <span className="min-w-0">
                          <span className="block font-semibold text-gray-900 dark:text-white">{opt.label}</span>
                          <span className="block text-[11px] text-gray-500 dark:text-slate-300">{opt.hint}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>

              {/* Auto Payment Reminder Setting */}
              <div className="rounded-xl border border-gray-200 dark:border-slate-700/80 bg-gray-50/70 dark:bg-slate-800/50 p-3.5 space-y-2">
                <div>
                  <label className="block text-xs font-bold text-gray-800 dark:text-slate-100">
                    Auto Payment Reminder (Pending Orders)
                  </label>
                  <p className="text-[11px] text-gray-500 dark:text-slate-300 mt-0.5">
                    Automatically send one polite WhatsApp payment nudge if an order stays pending (within Meta&apos;s 24h window).
                  </p>
                </div>
                <select
                  value={settingsAutoRemindHours}
                  onChange={(e) => setSettingsAutoRemindHours(Number(e.target.value))}
                  className="w-full sm:w-72 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm font-semibold focus:outline-none focus:ring-2 focus:ring-emerald-500"
                >
                  <option value={0}>Off (Manual Reminders Only)</option>
                  <option value={1}>After 1 hour</option>
                  <option value={2}>After 2 hours</option>
                  <option value={6}>After 6 hours</option>
                  <option value={12}>After 12 hours</option>
                </select>
              </div>

              {isPartnerStore ? (
                <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50/60 dark:bg-emerald-950/30 p-3.5 flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-0.5 max-w-xl">
                    <div className="flex items-center gap-2">
                      <span className="inline-block w-2 h-2 rounded-full bg-emerald-500" />
                      <h4 className="text-xs font-extrabold text-emerald-950 dark:text-emerald-100">
                        Connected via {partnerBrandName} Live Sync
                      </h4>
                    </div>
                    <p className="text-[11px] text-emerald-900/80 dark:text-emerald-200/80">
                      Live inventory, staff sync, WhatsApp gateway routing, website widget, and API connectors are managed automatically by {partnerBrandName}.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowHelpModal(true)}
                    className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer shrink-0"
                  >
                    Request {partnerBrandName} Admin Support
                  </button>
                </div>
              ) : (
                <>
              {/* Live Business Database API (Any Tables) */}
              <details className="rounded-xl border border-gray-200 dark:border-slate-700/80 bg-gray-50/70 dark:bg-slate-800/50 p-3.5">
                <summary className="cursor-pointer text-xs font-bold text-gray-700 dark:text-slate-200 flex items-center justify-between">
                  <span>Live Database API (Any Tables: {settingsLiveSources.length})</span>
                  {!hasStoreFeature("feature_live_api_plug") ? (
                    <span className="text-[10px] font-black uppercase px-2 py-0.5 rounded-full bg-amber-100 text-amber-900">
                      Upgrade Plan
                    </span>
                  ) : settingsLiveSources.length > 0 && (
                    <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40">
                      Linked
                    </span>
                  )}
                </summary>
                <div className={`mt-3 space-y-2.5 ${!hasStoreFeature("feature_live_api_plug") ? "opacity-50 pointer-events-none select-none" : ""}`}>
                  {!hasStoreFeature("feature_live_api_plug") && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] font-bold text-amber-900">
                      Live Database API connectors require upgrading your WhatsFlow Business plan.
                    </div>
                  )}
                  <p className="text-[11px] text-gray-500 dark:text-slate-300">
                    Connect any database table endpoints for this business (e.g. products, sales, services, bookings, rooms) so the AI fetches live records directly.
                  </p>
                  {settingsLiveSources.map((src, idx) => (
                    <div
                      key={idx}
                      className="rounded-xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 p-2.5 space-y-2"
                    >
                      <div className="grid sm:grid-cols-12 gap-2">
                        <input
                          type="text"
                          value={src.name}
                          onChange={(e) =>
                            setSettingsLiveSources((prev) =>
                              prev.map((item, i) => (i === idx ? { ...item, name: e.target.value } : item))
                            )
                          }
                          placeholder="Table name (e.g. products, sales, services)"
                          className="sm:col-span-4 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-1.5 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                        />
                        <input
                          type="url"
                          value={src.url}
                          onChange={(e) =>
                            setSettingsLiveSources((prev) =>
                              prev.map((item, i) => (i === idx ? { ...item, url: e.target.value } : item))
                            )
                          }
                          placeholder="https://your-domain.com/api/ai/products"
                          className="sm:col-span-8 bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-1.5 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                        />
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="text"
                          value={src.description || ""}
                          onChange={(e) =>
                            setSettingsLiveSources((prev) =>
                              prev.map((item, i) => (i === idx ? { ...item, description: e.target.value } : item))
                            )
                          }
                          placeholder="What is in this table? (e.g. Doctors & consultation slots, Available apartments)"
                          className="flex-1 min-w-[200px] bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
                        />
                        {(() => {
                          const isSensitive = SENSITIVE_CUSTOMER_TABLES.has((src.name || "").trim().toLowerCase());
                          return (
                            <label
                              title={
                                isSensitive
                                  ? "Sensitive table names stay blocked from customers unless enabled manually under Staff & Role Permissions."
                                  : "Allow customers on WhatsApp and your website chatbox to query this endpoint"
                              }
                              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl border text-[11px] font-semibold select-none ${
                                isSensitive
                                  ? "bg-gray-100 dark:bg-slate-800 border-gray-200 dark:border-slate-700 text-gray-400 cursor-not-allowed"
                                  : "bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-500/40 text-emerald-800 dark:text-emerald-200 cursor-pointer"
                              }`}
                            >
                              <input
                                type="checkbox"
                                disabled={isSensitive}
                                checked={!isSensitive && Boolean(src.public_read)}
                                onChange={(e) =>
                                  setSettingsLiveSources((prev) =>
                                    prev.map((item, i) => (i === idx ? { ...item, public_read: e.target.checked } : item))
                                  )
                                }
                              />
                              <span>{isSensitive ? "Staff Only" : "Allow Customers"}</span>
                            </label>
                          );
                        })()}
                        <button
                          type="button"
                          onClick={() => {
                            const srcLabel = (src.name || src.url || `Source #${idx + 1}`).trim();
                            confirmAction({
                              title: `Remove Live Data Source "${srcLabel}"?`,
                              message: "Remove this live API endpoint from your workspace configuration? The AI will stop querying it once saved.",
                              confirmLabel: "Yes, Remove Source",
                              variant: "danger",
                              onConfirm: () => {
                                setSettingsLiveSources((prev) => prev.filter((_, i) => i !== idx));
                              },
                            });
                          }}
                          className="text-xs font-bold text-rose-600 dark:text-rose-400 hover:underline px-2 cursor-pointer"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ))}
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        setSettingsLiveSources((prev) => [...prev, { name: "", url: "", description: "", public_read: false }])
                      }
                      className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
                    >
                      + Add Table / Endpoint
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowBulkLive((v) => !v)}
                      className="px-3 py-1.5 rounded-xl text-xs font-bold bg-gray-200 dark:bg-slate-700 hover:bg-gray-300 dark:hover:bg-slate-600 text-gray-800 dark:text-white cursor-pointer"
                    >
                      {showBulkLive ? "Hide Bulk Paste" : "Bulk Paste Tables"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowApiGuide((v) => !v)}
                      className="px-3 py-1.5 rounded-xl text-xs font-bold bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 cursor-pointer"
                    >
                      {showApiGuide ? "Hide Developer Guide" : "API Format Guide"}
                    </button>
                    <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-amber-100 dark:bg-amber-900/50 hover:bg-amber-200 dark:hover:bg-amber-900/70 text-amber-900 dark:text-amber-100 border border-amber-300 dark:border-amber-500/40 cursor-pointer">
                      <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" />
                      </svg>
                      <span>Upload CSV / JSON</span>
                      <input
                        type="file"
                        accept=".csv,.json,.txt"
                        onChange={(e) => void handleBulkLiveFileUpload(e)}
                        className="hidden"
                      />
                    </label>
                    <button
                      type="button"
                      disabled={savingLiveApi}
                      onClick={() => void saveLiveApiConfig(false)}
                      className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-700 hover:bg-emerald-800 text-white disabled:opacity-60 cursor-pointer"
                    >
                      <ButtonLoader busy={savingLiveApi} busyText="Saving..." idleText="Save Live Tables" />
                    </button>
                    {settingsLiveSources.length > 0 && (
                      <>
                        <button
                          type="button"
                          disabled={testingLiveApi || savingLiveApi}
                          onClick={() => void runLiveApiTestOnly()}
                          className="px-3 py-1.5 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer"
                        >
                          <ButtonLoader busy={testingLiveApi} busyText="Testing..." idleText="Test Endpoints" />
                        </button>
                        <button
                          type="button"
                          disabled={testingLiveApi || savingLiveApi}
                          onClick={() => void handleTestLiveApi()}
                          className="px-3 py-1.5 rounded-xl text-xs font-bold bg-sky-600 hover:bg-sky-700 text-white disabled:opacity-60 cursor-pointer"
                        >
                          <ButtonLoader busy={testingLiveApi} busyText="Testing..." idleText="Save & Test Endpoints" />
                        </button>
                      </>
                    )}
                  </div>
                  {showBulkLive && (
                    <div className="rounded-xl bg-white dark:bg-slate-900 border border-emerald-200 dark:border-emerald-500/40 p-3 space-y-2">
                      <p className="text-[11px] font-semibold text-gray-700 dark:text-slate-200">
                        Paste multiple tables at once (one per line, e.g. <code className="font-mono">products -&gt; https://... (Description: ...)</code> or <code className="font-mono">name | url | description</code> or JSON):
                      </p>
                      <textarea
                        rows={5}
                        value={bulkLiveText}
                        onChange={(e) => setBulkLiveText(e.target.value)}
                        placeholder={"products -> https://api.yourbusiness.com/v1/products (Description: Live inventory and pricing)\nappointments -> https://api.yourbusiness.com/v1/appointments (Description: Clinic booking slots)\nlistings -> https://api.yourbusiness.com/v1/listings (Description: Available properties)\nshipments -> https://api.yourbusiness.com/v1/shipments (Description: Tracking updates)"}
                        className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                      />
                      <button
                        type="button"
                        disabled={!bulkLiveText.trim()}
                        onClick={handleBulkParseLiveSources}
                        className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 cursor-pointer"
                      >
                        Parse &amp; Add All
                      </button>
                    </div>
                  )}
                  {showApiGuide && (
                    <div className="rounded-xl bg-indigo-50/70 dark:bg-slate-900 border border-indigo-200 dark:border-indigo-500/40 p-3 space-y-1.5 text-[11px] text-slate-700 dark:text-slate-200">
                      <div className="font-extrabold text-indigo-900 dark:text-indigo-200">Developer REST API Contract (Any Backend Stack)</div>
                      <p>WhatsFlow calls your GET endpoint with optional query params <code className="font-mono">?search=&amp;limit=20&amp;table=&lt;name&gt;</code> and sends your chosen auth header (<code className="font-mono">X-API-Key</code>, <code className="font-mono">Authorization: Bearer ...</code>, or custom header).</p>
                      <p>Return JSON either as a raw array <code className="font-mono">[&#123;...&#125;]</code> or wrapped in <code className="font-mono">&#123; &quot;items&quot;: [...] &#125;</code> / <code className="font-mono">&#123; &quot;data&quot;: [...] &#125;</code> / <code className="font-mono">&#123; &quot;&lt;table_name&gt;&quot;: [...] &#125;</code> (for example <code className="font-mono">&#123; &quot;appointments&quot;: [...] &#125;</code>).</p>
                      <p>For write actions back to your server, configure your Outbound Webhook URL below to receive signed <code className="font-mono">POST</code> JSON events (<code className="font-mono">order.created</code>, <code className="font-mono">appointment.booked</code>, <code className="font-mono">escalation.triggered</code>, <code className="font-mono">lead.captured</code>).</p>
                    </div>
                  )}
                  <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                    <div className="sm:col-span-4">
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                        API Auth Method
                      </label>
                      <select
                        value={settingsLiveAuthType}
                        onChange={(e) => setSettingsLiveAuthType(e.target.value as "x_api_key" | "bearer" | "custom_header" | "none")}
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
                      >
                        <option value="x_api_key">X-API-Key Header</option>
                        <option value="bearer">Bearer Token (Authorization)</option>
                        <option value="custom_header">Custom Header Name</option>
                        <option value="none">No Auth / Public GET</option>
                      </select>
                    </div>
                    {settingsLiveAuthType === "custom_header" && (
                      <div className="sm:col-span-4">
                        <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                          Custom Header Name
                        </label>
                        <input
                          value={settingsLiveAuthHeader}
                          onChange={(e) => setSettingsLiveAuthHeader(e.target.value)}
                          placeholder="e.g. X-Auth-Token or apikey"
                          className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                        />
                      </div>
                    )}
                    <div className={settingsLiveAuthType === "custom_header" ? "sm:col-span-4" : "sm:col-span-8"}>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                        {settingsLiveAuthType === "bearer"
                          ? "Bearer API Token"
                          : settingsLiveAuthType === "custom_header"
                          ? "Custom Header Value"
                          : settingsLiveAuthType === "none"
                          ? "API Secret (Disabled)"
                          : "API Key Header (X-API-Key)"}
                      </label>
                      <PasswordInput
                        preventAutofill
                        disabled={settingsLiveAuthType === "none"}
                        value={settingsLiveApiKey}
                        onChange={(e) => setSettingsLiveApiKey(e.target.value)}
                        placeholder={
                          settingsLiveAuthType === "none"
                            ? "No key needed for public endpoints"
                            : activeBiz?.has_live_api_key
                            ? "Saved securely (leave blank to keep current key)"
                            : "Optional secret key or token..."
                        }
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs sm:text-sm font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-50"
                      />
                      <div className="mt-1.5">
                        <button
                          type="button"
                          disabled={savingSettings || Boolean(savingSectionKey)}
                          onClick={() =>
                            void saveSettingsPatch({
                              sectionKey: "live_api_key",
                              title: "Live API Credentials Saved",
                              message: "Live Database API tables and auth header key saved.",
                            })
                          }
                          className="px-3 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/50 hover:bg-emerald-100 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40 text-[11px] font-bold cursor-pointer disabled:opacity-50"
                        >
                          <ButtonLoader busy={savingSectionKey === "live_api_key"} busyText="Saving..." idleText="Save API Key & Auth Settings" />
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              </details>

              {/* Outbound Actions Webhook (Write Sync to Any Business Backend / CRM) */}
              <details className="rounded-xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/40 dark:bg-slate-800/50 p-3.5">
                <summary className="cursor-pointer text-xs font-bold text-indigo-800 dark:text-indigo-200 flex items-center justify-between">
                  <span>Outbound Actions Webhook (Push Bookings, Orders &amp; Leads to Your API)</span>
                  {activeBiz?.webhook_url && (
                    <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-indigo-100 dark:bg-indigo-500/20 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40">
                      Connected
                    </span>
                  )}
                </summary>
                <div className="mt-3 space-y-2.5">
                  <p className="text-[11px] text-gray-600 dark:text-slate-300">
                    Receive real-time signed JSON POST notifications whenever the AI books an appointment, captures an order, submits a website request, or escalates a customer.
                  </p>
                  <div className="grid sm:grid-cols-2 gap-2.5">
                    <div>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                        Webhook Receiver URL (POST)
                      </label>
                      <input
                        type="url"
                        value={settingsWebhookUrl}
                        onChange={(e) => setSettingsWebhookUrl(e.target.value)}
                        placeholder="https://api.yourbusiness.com/webhooks/whatsflow"
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                        Webhook Signing Secret (HMAC-SHA256)
                      </label>
                      <PasswordInput
                        preventAutofill
                        value={settingsWebhookSecret}
                        onChange={(e) => setSettingsWebhookSecret(e.target.value)}
                        placeholder={
                          activeBiz?.has_webhook_secret
                            ? "Saved securely (leave blank to keep current secret)"
                            : "Optional secret sent in X-WhatsFlow-Signature"
                        }
                        className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] text-gray-500 dark:text-slate-400">
                      Save your Webhook URL / Signing Secret right here before sending a test event.
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={savingSettings || Boolean(savingSectionKey)}
                        onClick={() =>
                          void saveSettingsPatch({
                            sectionKey: "webhook",
                            title: "Webhook Settings Saved",
                            message: "Outbound Webhook URL and signing secret saved.",
                          })
                        }
                        className="px-3 py-1.5 rounded-xl text-xs font-bold bg-white dark:bg-slate-900 hover:bg-indigo-50 text-indigo-700 dark:text-indigo-200 border border-indigo-300 dark:border-indigo-500/40 disabled:opacity-60 cursor-pointer"
                      >
                        <ButtonLoader busy={savingSectionKey === "webhook"} busyText="Saving..." idleText="Save Webhook Settings" />
                      </button>
                      <button
                        type="button"
                        disabled={testingWebhook || !activeBiz?.webhook_url}
                        onClick={() => void handleTestWebhook()}
                        className="px-3 py-1.5 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer"
                      >
                        <ButtonLoader busy={testingWebhook} busyText="Sending..." idleText="Test Webhook" />
                      </button>
                    </div>
                  </div>
                </div>
              </details>

              {/* Public Website Chatbox Embed (1-Line Script for Any Company Website) */}
              <details className="rounded-xl border border-sky-200 dark:border-sky-500/40 bg-sky-50/40 dark:bg-slate-800/50 p-3.5">
                <summary className="cursor-pointer text-xs font-bold text-sky-900 dark:text-sky-200 flex items-center justify-between">
                  <span>Website Chatbox Embed (Floating AI + Chat on WhatsApp Widget)</span>
                  {!hasStoreFeature("feature_web_chatbox") ? (
                    <span className="text-[10px] font-black uppercase px-2 py-0.5 rounded-full bg-amber-100 text-amber-900">
                      Upgrade Plan
                    </span>
                  ) : activeBiz?.widget_key && (
                    <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-500/20 text-sky-700 dark:text-sky-200 border border-sky-200 dark:border-sky-500/40">
                      Active
                    </span>
                  )}
                </summary>
                <div className="mt-3 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[11px] text-gray-600 dark:text-slate-300 max-w-xl">
                      {!hasStoreFeature("feature_web_chatbox")
                        ? `Your current plan (${activeBiz?.subscription_plan_name || "Current Plan"}) does not include the embeddable Website Chatbox Widget.`
                        : activeBiz?.external_store_id
                        ? `Put a floating AI assistant with a direct Chat on WhatsApp button (#${activeBiz?.store_code || "CODE"}) on your website.`
                        : "Put a floating AI assistant on your website (WordPress, Shopify, React, HTML). Connect your Business WhatsApp Number below to activate Chat on WhatsApp."}
                    </p>
                    <button
                      type="button"
                      disabled={togglingWidget || !hasStoreFeature("feature_web_chatbox")}
                      onClick={() => void handleTogglePublicWidget()}
                      className={`px-3.5 py-1.5 rounded-xl text-xs font-bold border transition cursor-pointer disabled:opacity-50 ${
                        activeBiz?.widget_key
                          ? "bg-rose-50 dark:bg-rose-950/50 text-rose-700 dark:text-rose-200 border-rose-200 dark:border-rose-500/40"
                          : "bg-sky-600 text-white border-sky-600 hover:bg-sky-700"
                      }`}
                    >
                      <ButtonLoader
                        busy={togglingWidget}
                        busyText="Updating..."
                        idleText={!hasStoreFeature("feature_web_chatbox") ? "Locked (Upgrade Plan)" : activeBiz?.widget_key ? "Disable Website Widget" : "Enable Website Widget"}
                      />
                    </button>
                  </div>
                  {activeBiz?.widget_key && (
                    <div className="space-y-1.5">
                      <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-200">
                        Paste this 1-line script before &lt;/body&gt; on your website:
                      </label>
                      <div className="flex items-center gap-2">
                        <input
                          readOnly
                          value={`<script src="${API_BASE}/embed/widget.js" data-key="${activeBiz.widget_key}" async></script>`}
                          className="flex-1 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-800 dark:text-slate-100 rounded-xl px-3 py-2 text-xs font-mono"
                        />
                        <button
                          type="button"
                          onClick={() => {
                            const tag = `<script src="${API_BASE}/embed/widget.js" data-key="${activeBiz.widget_key}" async></script>`;
                            void navigator.clipboard?.writeText(tag);
                            notify("Embed script copied to clipboard!", "Copied");
                          }}
                          className="px-3 py-2 rounded-xl text-xs font-bold bg-slate-900 text-white cursor-pointer shrink-0"
                        >
                          Copy Script
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </details>

              {/* WhatsApp Connection (Dedicated Business Number / Meta Cloud API) */}
              <details
                open={!activeBiz?.external_store_id && !activeBiz?.has_whatsapp_phone}
                className="rounded-xl border border-gray-200 dark:border-slate-700/80 bg-gray-50/70 dark:bg-slate-800/50 p-3.5"
              >
                <summary className="cursor-pointer text-xs font-bold text-gray-700 dark:text-slate-200 flex items-center justify-between">
                  <span>
                    {activeBiz?.external_store_id
                      ? "Developer Options (Dedicated WhatsApp Connection)"
                      : "WhatsApp Connection (Connect Your Own Business Number)"}
                  </span>
                  {activeBiz?.has_whatsapp_phone && (
                    <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-200 border border-emerald-200 dark:border-emerald-500/40">
                      Connected
                    </span>
                  )}
                </summary>
                <div className="mt-3 space-y-3">
                  <div>
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                      Meta WhatsApp Phone Number ID
                    </label>
                    <input
                      value={settingsPhoneId}
                      onChange={(e) => setSettingsPhoneId(e.target.value)}
                      autoComplete="off"
                      placeholder={
                        activeBiz?.has_whatsapp_phone
                          ? "Saved securely (leave blank to keep current ID, or paste a new ID to replace)"
                          : "Paste Meta Phone Number ID to connect this business..."
                      }
                      className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                    <p className="text-[11px] text-gray-500 dark:text-slate-300 mt-1">
                      Cleared automatically after saving for privacy. Required for dedicated WhatsApp numbers outside shared gateways.
                    </p>
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-gray-700 dark:text-slate-100 mb-1">
                      Business WhatsApp Phone Number (For Website Chat on WhatsApp)
                    </label>
                    <input
                      value={settingsWhatsappDisplayNumber}
                      onChange={(e) => setSettingsWhatsappDisplayNumber(e.target.value)}
                      placeholder="e.g. +2348012345678"
                      className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white placeholder-gray-400 dark:placeholder-slate-300 rounded-xl px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                  </div>
                  <div>
                    <button
                      type="button"
                      disabled={savingSettings || Boolean(savingSectionKey)}
                      onClick={() =>
                        void saveSettingsPatch({
                          sectionKey: "whatsapp",
                          title: "WhatsApp Connection Saved",
                          message: "WhatsApp Phone Number ID and display number saved.",
                        })
                      }
                      className="px-3.5 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={savingSectionKey === "whatsapp"} busyText="Saving..." idleText="Save WhatsApp Connection" />
                    </button>
                  </div>
                </div>
              </details>
                </>
              )}

              {/* Dashboard Login Accounts */}
              <details className="rounded-xl border border-gray-200 dark:border-slate-700/80 bg-gray-50/70 dark:bg-slate-800/50 p-3.5">
                <summary className="cursor-pointer text-xs font-bold text-gray-700 dark:text-slate-200 flex items-center justify-between">
                  <span>Dashboard Login Accounts ({teamMembers.length})</span>
                  <span className="text-[11px] font-normal text-gray-500 dark:text-slate-300">
                    Invite team members by email &amp; password to log into this web dashboard
                  </span>
                </summary>
                <div className="mt-3 space-y-3">
                  {teamMembers.length > 0 && (
                    <div className="space-y-1.5">
                      {teamMembers.map((m) => (
                        <div
                          key={m.user_id}
                          className="flex items-center justify-between gap-2 bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 rounded-xl px-3 py-2 text-xs"
                        >
                          <div className="min-w-0">
                            <p className="font-bold text-gray-900 dark:text-white truncate">
                              {m.full_name || m.email}
                            </p>
                            <p className="text-[11px] text-gray-500 dark:text-slate-300 truncate">{m.email}</p>
                          </div>
                          <div className="flex items-center gap-2 shrink-0">
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-emerald-100 text-emerald-800 dark:bg-emerald-900/60 dark:text-emerald-200">
                              {m.role}
                            </span>
                            <button
                              type="button"
                              onClick={() => void handleRemoveTeamMember(m.user_id)}
                              className="text-rose-600 dark:text-rose-400 hover:underline text-[11px] font-semibold cursor-pointer"
                            >
                              Remove
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="grid sm:grid-cols-12 gap-2">
                    <input
                      type="email"
                      value={newMemberEmail}
                      onChange={(e) => setNewMemberEmail(e.target.value)}
                      placeholder="Staff email (e.g. agent@store.com)"
                      className="sm:col-span-5 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                    <PasswordInput
                      preventAutofill
                      wrapperClassName="sm:col-span-4"
                      value={newMemberPassword}
                      onChange={(e) => setNewMemberPassword(e.target.value)}
                      placeholder="Initial password (if new user)"
                      className="w-full bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
                    />
                    <select
                      value={newMemberRole}
                      onChange={(e) => setNewMemberRole(e.target.value as "agent" | "owner")}
                      className="sm:col-span-3 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2.5 py-2 text-xs font-semibold"
                    >
                      <option value="agent">Support Agent</option>
                      <option value="owner">Co-Owner</option>
                    </select>
                  </div>
                  <button
                    type="button"
                    disabled={savingMember || !newMemberEmail.trim()}
                    onClick={() => void handleAddTeamMember()}
                    className="px-3.5 py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 cursor-pointer"
                  >
                    {savingMember ? "Adding..." : "+ Add Team Member"}
                  </button>
                </div>
              </details>

              {/* Admin Setup Help */}
              <div className="rounded-xl border border-indigo-200 dark:border-indigo-500/40 bg-indigo-50/50 dark:bg-indigo-950/30 p-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-0.5 max-w-xl">
                  <h4 className="text-xs font-extrabold text-indigo-950 dark:text-indigo-100">
                    Need Setup Assistance?
                  </h4>
                  <p className="text-[11px] text-indigo-900/80 dark:text-indigo-200/80">
                    Having trouble plugging in your Meta WhatsApp Phone Number ID, AI tone, or live database APIs? Ask a Super Admin or Developer to assist with configuring this business.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => setShowPlatformHelpModal(true)}
                    className="px-3.5 py-2 rounded-xl text-xs font-bold bg-white dark:bg-slate-900 hover:bg-indigo-50 text-indigo-700 dark:text-indigo-200 border border-indigo-200 dark:border-indigo-500/40 cursor-pointer"
                  >
                    Help &amp; Developer Info
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowHelpModal(true)}
                    className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-indigo-600 hover:bg-indigo-700 text-white cursor-pointer"
                  >
                    Request Admin Setup Help
                  </button>
                </div>
              </div>

              <div className="pt-3 border-t border-gray-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="submit"
                    disabled={savingSettings || Boolean(savingSectionKey)}
                    className="bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-bold px-5 py-2.5 rounded-xl disabled:opacity-60 cursor-pointer"
                  >
                    <ButtonLoader busy={savingSettings} busyText="Saving All Settings..." idleText="Save All Store Settings" />
                  </button>
                  {!isPartnerStore && (
                    <span className="text-xs text-gray-500 dark:text-slate-300">
                      Or delete this store permanently
                    </span>
                  )}
                </div>
                {!isPartnerStore && (
                  <button
                    type="button"
                    onClick={handleDeleteBusiness}
                    className="px-3.5 py-2 rounded-xl text-xs font-bold bg-rose-50 dark:bg-rose-500/20 hover:bg-rose-100 dark:hover:bg-rose-500/30 text-rose-700 dark:text-rose-200 border border-rose-200 dark:border-rose-500/40 cursor-pointer shrink-0"
                  >
                    Delete Store
                  </button>
                )}
              </div>
            </form>

            {selectedBizId > 0 && (
              <div className="mt-6">
                <AutomationControlsCard
                  settingsUrl={`/api/v1/businesses/${selectedBizId}/automation-settings`}
                  digestNowUrl={`/api/v1/businesses/${selectedBizId}/digest/send-now`}
                  missedDemandsUrl={`/api/v1/businesses/${selectedBizId}/missed-demands`}
                  resolveDemandUrlBase={`/api/v1/businesses/${selectedBizId}/missed-demands`}
                  enabledFeatures={activeBiz?.enabled_features}
                />
              </div>
            )}
          </section>
          ))}

        {/* TAB 6: VOICE AI & CALLS (Pinned off while LiveKit/Modal/SIP keys are unconfigured) */}
        {LIVE_VOICE_AI_ENABLED && activeTab === "voice" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="Multilingual Voice AI, Cloning & Call Analytics"
              description="Live voice calls, multilingual speech models, voice cloning samples, and call transcripts are protected in Public Demo Mode. Unlock Owner Mode to test and configure Voice AI."
              features={[
                { title: "Multilingual & Regional Voice Support", detail: "Supports global English, Whisper speech recognition, regional accents (including Nigerian English, Pidgin, Yoruba, Igbo, Hausa), and 5-10s custom voice cloning." },
                { title: "Live Database Integration", detail: "Answers calls from connected live APIs, logs orders/bookings, records calls, and triggers WhatsApp follow-ups." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : (
            <VoiceCallsTab
              businessId={selectedBizId}
              businessName={activeBiz?.name || "Store"}
              isDemoSandbox={isDemoSandbox}
              onToast={pushToast}
              onTryDemo={() => setActiveTab("chat")}
              onVoiceCountChange={setVoiceCallCount}
              onOpenChatThread={(phone) => {
                handleSelectConversation(phone);
                setActiveTab("chat");
              }}
            />
          ))}

        {activeTab === "messages" &&
          (isDemoSandbox ? (
            <LockedOwnerPanel
              badge="Owner Protected"
              title="Store Message Log (WhatsApp & Chatbox)"
              description="Review incoming WhatsApp messages and Web Chatbox inquiries by day and manage deleted logs in Owner Mode."
              features={[
                { title: "Separate WhatsApp & Chatbox Logs", detail: "View WhatsApp sender names, phone numbers, and message types separately from anonymous Web Chatbox inquiries." },
                { title: "Date Filters & Cleanup", detail: "Filter messages by Today, Yesterday, Past 7 Days, Past 2 Weeks, or All Time and delete unwanted logs." },
              ]}
              onTryDemo={() => setActiveTab("chat")}
              onUnlock={() => setShowUnlockModal(true)}
            />
          ) : !hasStoreFeature("feature_message_logs") ? (
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-amber-200 dark:border-amber-800/50 p-6 text-center space-y-2">
              <div className="text-sm font-extrabold text-amber-900 dark:text-amber-200">
                Message Log Requires Plan Upgrade
              </div>
              <p className="text-xs text-gray-600 dark:text-slate-300 max-w-md mx-auto">
                Your current WhatsFlow plan ({activeBiz?.subscription_plan_name || "Current Plan"}) does not include the full Store Message Log &amp; Escalation history.
              </p>
            </div>
          ) : (
            <MessageLogPanel
              listUrl={`/api/v1/businesses/${selectedBizId}/message-logs`}
              deleteUrl={`/api/v1/businesses/${selectedBizId}/message-logs/delete`}
              title={`${activeBiz?.name || "Store"} Message Log`}
              subtitle="Review incoming WhatsApp messages and Web Chatbox inquiries for this store by day."
              canExport={hasStoreFeature("feature_data_exports")}
            />
          ))}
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
                className="font-semibold text-emerald-700 dark:text-emerald-300 hover:underline"
              >
                {authStatus.platform_info.support_email}
              </a>
            </>
          )}
        </footer>
      </main>

      {/* ORDER DETAIL & WHATSAPP FOLLOW-UP MODAL */}
      {selectedOrder && (
        <div
          className="fixed inset-0 z-50 bg-black/65 backdrop-blur-[2px] flex items-center justify-center p-4"
          onClick={() => setSelectedOrder(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700/80 shadow-xl w-full max-w-md max-h-[90vh] overflow-y-auto p-5 space-y-4"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="font-extrabold text-base text-gray-900 dark:text-white">Order #{selectedOrder.id}</h2>
                <p className="text-xs text-gray-500 dark:text-slate-200 mt-0.5">{formatDateTime(selectedOrder.created_at)}</p>
              </div>
              <span
                className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border capitalize ${getStatusPillClass(
                  selectedOrder.payment_status
                )}`}
              >
                {selectedOrder.payment_status}
              </span>
            </div>

            <div className="py-3 border-y border-dashed border-gray-200 dark:border-slate-700/80 space-y-2 text-xs sm:text-sm">
              <div className="flex justify-between gap-3">
                <span className="text-gray-500 dark:text-slate-200">Customer</span>
                <span className="font-bold text-gray-900 dark:text-white text-right">{selectedOrder.customer_name || "Unknown"}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-gray-500 dark:text-slate-200">Phone</span>
                <span className="font-mono text-gray-900 dark:text-white">{selectedOrder.customer_phone}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-gray-500 dark:text-slate-200">Items</span>
                <span className="font-semibold text-gray-900 dark:text-white text-right">{selectedOrder.item_summary}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-gray-500 dark:text-slate-200">Amount</span>
                <span className="font-black text-emerald-700 dark:text-emerald-300">{formatNgn(selectedOrder.amount_ngn)}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-gray-500 dark:text-slate-200">Payment Method</span>
                <span className="font-semibold text-gray-900 dark:text-white text-right">
                  {formatPaymentMethod(selectedOrder.payment_method)}
                </span>
              </div>
              {selectedOrder.payment_url && (
                <div className="flex justify-between gap-3">
                  <span className="text-gray-500 dark:text-slate-200">Checkout Link</span>
                  <a
                    href={selectedOrder.payment_url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-semibold text-sky-600 dark:text-sky-300 underline text-right"
                  >
                    Open Payment Link
                  </a>
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <a
                href={buildWhatsAppFollowUpUrl(selectedOrder)}
                target="_blank"
                rel="noreferrer"
                className="flex-1 text-center bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold px-3.5 py-2.5 rounded-xl"
              >
                Follow Up on WhatsApp
              </a>
              <button
                type="button"
                onClick={() => {
                  handleSelectConversation(selectedOrder.customer_phone);
                  setSelectedOrder(null);
                  setActiveTab("chat");
                }}
                className="px-3.5 py-2.5 rounded-xl text-xs font-semibold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white cursor-pointer"
              >
                Open Thread
              </button>
              <button
                type="button"
                onClick={() => setSelectedOrder(null)}
                className="px-3.5 py-2.5 rounded-xl text-xs font-semibold border border-gray-300 dark:border-slate-700 text-gray-700 dark:text-white hover:bg-gray-50 dark:hover:bg-slate-800/70 dark:hover:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {showUnlockModal && (
        <LockScreen
          isModal
          authStatus={authStatus}
          onUnlocked={loadBusinesses}
          onCloseModal={() => setShowUnlockModal(false)}
        />
      )}
      <AccountSettingsModal
        open={showAccountModal}
        onClose={() => setShowAccountModal(false)}
        onUpdated={loadBusinesses}
      />
      {showPlatformHelpModal && (
        <div
          className="fixed inset-0 z-[78] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowPlatformHelpModal(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 shadow-2xl w-full max-w-lg max-h-[88vh] overflow-y-auto p-5 space-y-4"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <span className="inline-block text-[10px] font-extrabold uppercase tracking-wider px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-950/60 text-sky-700 dark:text-sky-200 mb-1">
                  Help &amp; Platform Credits
                </span>
                <h3 className="text-base font-black text-gray-900 dark:text-white">
                  WhatsFlow AI Setup &amp; Support Center
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setShowPlatformHelpModal(false)}
                className="text-xs font-bold text-gray-500 hover:text-gray-900 dark:hover:text-white cursor-pointer"
              >
                Close
              </button>
            </div>

            <div className="rounded-xl border border-gray-200 dark:border-slate-800 bg-gray-50 dark:bg-slate-800/50 p-3.5 space-y-2 text-xs text-gray-700 dark:text-slate-200">
              <div className="font-extrabold text-gray-900 dark:text-white">Quick Onboarding Checklist</div>
              <ol className="list-decimal pl-4 space-y-1.5 leading-relaxed">
                <li><strong>Create Your Business:</strong> New owner-submitted businesses start as <em>Pending Approval</em>. Use <strong>Escalate to Admin</strong> or WhatsApp for fast approval.</li>
                <li><strong>Connect WhatsApp:</strong> Paste your <strong>Meta WhatsApp Phone Number ID</strong> under Business Settings so customers reach your AI directly.</li>
                <li><strong>Add Knowledge &amp; Prices:</strong> Upload PDFs, paste FAQs, or attach <strong>Live Database APIs</strong> under Knowledge Base / Settings.</li>
                <li><strong>Add Staff &amp; Roles:</strong> Register branch managers, cashiers, or owners under Team &amp; Staff so WhatsApp recognizes them automatically.</li>
              </ol>
            </div>

            <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/40 bg-emerald-50/70 dark:bg-emerald-950/30 p-3.5 space-y-2">
              <div className="text-xs font-extrabold text-emerald-950 dark:text-emerald-100">
                Built &amp; Maintained By
              </div>
              <div className="text-sm font-black text-gray-900 dark:text-white">
                {authStatus?.platform_info?.developer_name || "Azeez Ololade Musa"}
              </div>
              <p className="text-[11px] text-gray-600 dark:text-slate-300">
                Platform Software Developer &amp; Systems Architect
                {authStatus?.platform_info?.support_email ? ` · ${authStatus.platform_info.support_email}` : ""}
              </p>
              {!authStatus?.platform_info?.developer_name && authStatus?.is_super_admin && (
                <a
                  href="/admin"
                  className="inline-block text-[11px] font-bold text-indigo-700 dark:text-indigo-300 underline"
                >
                  Set Developer Name in Super Admin -&gt; Platform General AI
                </a>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
              {(authStatus?.platform_info?.support_whatsapp || authStatus?.admin_whatsapp_number) && (
                <a
                  href={`https://wa.me/${(authStatus?.platform_info?.support_whatsapp || authStatus?.admin_whatsapp_number || "").replace(/\D/g, "")}?text=${encodeURIComponent(
                    `Hello Support, I need assistance with ${activeBiz?.name || "my WhatsFlow workspace"}.`
                  )}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white"
                >
                  Chat on WhatsApp
                </a>
              )}
              {selectedBizId > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setShowPlatformHelpModal(false);
                    setShowHelpModal(true);
                  }}
                  className="px-3.5 py-2 rounded-xl text-xs font-extrabold bg-indigo-600 hover:bg-indigo-700 text-white cursor-pointer"
                >
                  Request Admin Setup Help
                </button>
              )}
            </div>
          </div>
        </div>
      )}
      {showHelpModal && selectedBizId > 0 && (
        <div
          className="fixed inset-0 z-[75] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowHelpModal(false)}
        >
          <form
            onSubmit={handleRequestHelp}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 shadow-2xl w-full max-w-md p-5 space-y-3.5"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-sm font-black text-gray-900 dark:text-white">Request Admin Setup Help</h3>
                <p className="text-[11px] text-gray-500 dark:text-slate-300">
                  For {activeBiz?.name || `Business #${selectedBizId}`}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowHelpModal(false)}
                className="text-xs font-bold text-gray-500 hover:text-gray-800 dark:hover:text-white cursor-pointer"
              >
                Close
              </button>
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">Topic</label>
              <select
                value={helpTopic}
                onChange={(e) => setHelpTopic(e.target.value)}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              >
                <option value="general">General Workspace Setup</option>
                <option value="whatsapp_setup">WhatsApp Phone Number ID Connection</option>
                <option value="live_apis">Live Database API &amp; Endpoints</option>
                <option value="knowledge_base">AI Knowledge, Catalog &amp; Tone</option>
                <option value="account_help">Fast-Track Approval &amp; Account Help</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-700 dark:text-slate-200 mb-1">
                What do you need help with? *
              </label>
              <textarea
                rows={4}
                required
                minLength={5}
                value={helpMessage}
                onChange={(e) => setHelpMessage(e.target.value)}
                placeholder="Describe where you got stuck or what you want Super Admin to help configure..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
            <label className="flex items-start gap-2 text-xs text-gray-700 dark:text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={helpAllowAccess}
                onChange={(e) => setHelpAllowAccess(e.target.checked)}
                className="mt-0.5 rounded text-indigo-600"
              />
              <span>Allow Super Admin / Developer to inspect and help update my business settings for this request.</span>
            </label>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setShowHelpModal(false)}
                className="px-3.5 py-2 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={sendingHelp || helpMessage.trim().length < 5}
                className="px-4 py-2 rounded-xl text-xs font-extrabold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer"
              >
                <ButtonLoader busy={sendingHelp} busyText="Sending Request..." idleText="Submit Help Request" />
              </button>
            </div>
          </form>
        </div>
      )}
      <ConfirmAlertModal
        dialog={confirmDialog}
        busy={confirmBusy}
        onClose={() => {
          if (!confirmBusy) setConfirmDialog(null);
        }}
        onConfirm={runConfirm}
      />

      {showTrashModal && (
        <div
          className="fixed inset-0 z-[80] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShowTrashModal(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl w-full max-w-lg max-h-[85vh] flex flex-col overflow-hidden animate-modal-pop"
          >
            <div className="px-5 py-4 border-b border-gray-200 dark:border-slate-700/80 flex items-center justify-between gap-2">
              <div>
                <h3 className="text-base font-black text-gray-900 dark:text-white">Recently Deleted (Trash)</h3>
                <p className="text-xs text-gray-500 dark:text-slate-300">
                  Restore soft-deleted messages or orders back to your store.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowTrashModal(false)}
                className="text-xs font-bold px-2.5 py-1.5 rounded-lg bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200 hover:bg-gray-200 dark:hover:bg-slate-700 cursor-pointer"
              >
                Close
              </button>
            </div>
            <div className="px-5 pt-3 flex items-center gap-2 border-b border-gray-200 dark:border-slate-700/80 pb-3">
              <button
                type="button"
                onClick={() => setTrashTab("messages")}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                  trashTab === "messages"
                    ? "bg-emerald-600 text-white"
                    : "bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200"
                }`}
              >
                Messages ({trashData.messages.length})
              </button>
              <button
                type="button"
                onClick={() => setTrashTab("orders")}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                  trashTab === "orders"
                    ? "bg-emerald-600 text-white"
                    : "bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-200"
                }`}
              >
                Orders ({trashData.orders.length})
              </button>
            </div>
            <div className="p-4 overflow-y-auto space-y-2.5 flex-1">
              {loadingTrash ? (
                <CardGridSkeleton count={2} label="Loading deleted items..." />
              ) : trashTab === "messages" ? (
                trashData.messages.length === 0 ? (
                  <p className="text-xs text-gray-500 dark:text-slate-300 text-center py-8">
                    No deleted messages in trash.
                  </p>
                ) : (
                  trashData.messages.map((m) => (
                    <div
                      key={m.id}
                      className="rounded-2xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/70 p-3 flex items-start justify-between gap-3"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-center gap-2 text-[11px]">
                          <span className="font-mono font-bold text-gray-900 dark:text-white">{m.customer_phone}</span>
                          <span className="px-1.5 py-0.5 rounded bg-gray-200 dark:bg-slate-700 text-gray-700 dark:text-slate-200 font-semibold">
                            {m.role}
                          </span>
                        </div>
                        <p className="text-xs text-gray-700 dark:text-slate-200 line-clamp-2">{m.content}</p>
                      </div>
                      <button
                        type="button"
                        disabled={restoringTrashKey === `msg-${m.id}`}
                        onClick={() => void handleRestoreMessage(m.id)}
                        className="shrink-0 px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-60 cursor-pointer"
                      >
                        <ButtonLoader
                          busy={restoringTrashKey === `msg-${m.id}`}
                          busyText="Restoring..."
                          idleText="Restore"
                        />
                      </button>
                    </div>
                  ))
                )
              ) : trashData.orders.length === 0 ? (
                <p className="text-xs text-gray-500 dark:text-slate-300 text-center py-8">
                  No deleted orders in trash.
                </p>
              ) : (
                trashData.orders.map((o) => (
                  <div
                    key={o.id}
                    className="rounded-2xl border border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-800/70 p-3 flex items-start justify-between gap-3"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center gap-2 text-xs">
                        <span className="font-bold text-gray-900 dark:text-white">
                          Order #{o.id} ({o.customer_name || o.customer_phone})
                        </span>
                        <span className="font-semibold text-emerald-700 dark:text-emerald-300">
                          {formatNgn(o.amount_ngn)}
                        </span>
                      </div>
                      <p className="text-xs text-gray-600 dark:text-slate-300 line-clamp-2">{o.item_summary}</p>
                    </div>
                    <button
                      type="button"
                      disabled={restoringTrashKey === `ord-${o.id}`}
                      onClick={() => void handleRestoreOrder(o.id)}
                      className="shrink-0 px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-60 cursor-pointer"
                    >
                      <ButtonLoader
                        busy={restoringTrashKey === `ord-${o.id}`}
                        busyText="Restoring..."
                        idleText="Restore"
                      />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {learnModal && (
        <div
          className="fixed inset-0 z-[80] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => {
            if (!savingLearn) setLearnModal(null);
          }}
        >
          <form
            onSubmit={handleSaveEscalationAnswer}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl w-full max-w-md p-6 space-y-4 animate-modal-pop"
          >
            <div>
              <h3 className="text-base font-black text-gray-900 dark:text-white">Teach AI This Answer</h3>
              <p className="text-xs text-gray-500 dark:text-slate-300 mt-0.5">
                Save the answer to your business catalog so the AI answers this automatically next time.
              </p>
            </div>
            <div className="space-y-1.5">
              <label className="block text-[11px] font-bold uppercase tracking-wide text-gray-600 dark:text-slate-300">
                Customer Question
              </label>
              <input
                value={learnModal.question}
                onChange={(e) => setLearnModal({ ...learnModal, question: e.target.value })}
                placeholder="Customer question..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2 text-xs sm:text-sm focus:outline-none focus:ring-2 focus:ring-sky-500"
              />
            </div>
            <div className="space-y-1.5">
              <label className="block text-[11px] font-bold uppercase tracking-wide text-gray-600 dark:text-slate-300">
                Your Answer for AI Catalog
              </label>
              <textarea
                autoFocus
                rows={4}
                required
                value={learnModal.answer}
                onChange={(e) => setLearnModal({ ...learnModal, answer: e.target.value })}
                placeholder="Write the official answer, price, or policy..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-xs sm:text-sm focus:outline-none focus:ring-2 focus:ring-sky-500 resize-y"
              />
            </div>
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                disabled={savingLearn}
                onClick={() => setLearnModal(null)}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingLearn || !learnModal.answer.trim()}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-extrabold bg-sky-600 hover:bg-sky-700 text-white cursor-pointer disabled:opacity-60 flex items-center justify-center"
              >
                <ButtonLoader busy={savingLearn} busyText="Indexing..." idleText="Save to AI Catalog" />
              </button>
            </div>
          </form>
        </div>
      )}

      {pinPrompt && (
        <div
          className="fixed inset-0 z-[85] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => {
            if (!pinPromptBusy) setPinPrompt(null);
          }}
        >
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!pinPromptValue.trim() || pinPromptBusy) return;
              setPinPromptBusy(true);
              setPinPromptError("");
              try {
                const res = await apiFetch(`/api/v1/businesses/${selectedBizId}/pins/verify`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ pin_type: pinPrompt.pinType, pin: pinPromptValue.trim() }),
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || "Incorrect PIN");
                const verifiedPin = pinPromptValue.trim();
                const cb = pinPrompt.onVerified;
                setPinPrompt(null);
                setPinPromptValue("");
                setPinPromptError("");
                await cb(verifiedPin);
              } catch (err) {
                const msg = err instanceof Error ? err.message : "PIN verification failed";
                setPinPromptError(msg);
                notifyError(msg);
              } finally {
                setPinPromptBusy(false);
              }
            }}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl w-full max-w-sm p-6 space-y-4 animate-modal-pop"
          >
            <div>
              <h3 className="text-base font-black text-gray-900 dark:text-white">{pinPrompt.title}</h3>
              <p className="text-xs text-gray-500 dark:text-slate-300 mt-0.5">{pinPrompt.subtitle}</p>
            </div>
            <PasswordInput
              preventAutofill
              name="store_pin_prompt"
              autoFocus
              required
              value={pinPromptValue}
              onChange={(e) => {
                setPinPromptValue(e.target.value);
                if (pinPromptError) setPinPromptError("");
              }}
              placeholder="Enter PIN..."
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-amber-500"
            />
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                disabled={pinPromptBusy}
                onClick={() => setPinPrompt(null)}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 text-gray-800 dark:text-white cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={pinPromptBusy || !pinPromptValue.trim()}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-extrabold bg-amber-500 hover:bg-amber-600 text-slate-950 cursor-pointer disabled:opacity-60 flex items-center justify-center"
              >
                <ButtonLoader busy={pinPromptBusy} busyText="Verifying..." idleText="Verify PIN" />
              </button>
            </div>
          </form>
        </div>
      )}

      {renameModal && (
        <div
          className="fixed inset-0 z-[80] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => {
            if (!savingRename) setRenameModal(null);
          }}
        >
          <form
            onSubmit={handleRenameContact}
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-3xl border border-gray-200 dark:border-slate-700/80 shadow-2xl w-full max-w-sm p-6 space-y-4 animate-modal-pop"
          >
            <div>
              <h3 className="text-base font-black text-gray-900 dark:text-white">Edit Contact Name</h3>
              <p className="text-xs text-gray-500 dark:text-slate-300 font-mono mt-0.5">{renameModal.phone}</p>
            </div>
            <input
              autoFocus
              value={renameModal.name}
              onChange={(e) => setRenameModal({ ...renameModal, name: e.target.value })}
              placeholder="Enter customer name..."
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                disabled={savingRename}
                onClick={() => setRenameModal(null)}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-800 dark:text-white cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingRename}
                className="flex-1 py-2.5 px-4 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-60 flex items-center justify-center"
              >
                <ButtonLoader busy={savingRename} busyText="Saving..." idleText="Save Name" />
              </button>
            </div>
          </form>
        </div>
      )}
      <StorePasskeyModal
        open={showLinkStoreModal}
        title="Link Another Store to Your Account"
        subtitle="Enter the Store #Code (or name) and its 6-digit Store OTP so your dashboard and WhatsApp AI recognize all stores you own."
        sourceStoreId={selectedBizId > 0 ? selectedBizId : null}
        mode="claim"
        onClose={() => setShowLinkStoreModal(false)}
        onSuccess={(res) => {
          setShowLinkStoreModal(false);
          void loadBusinesses();
          if (res.store?.id) {
            setSelectedBizId(res.store.id);
          }
        }}
      />
      <StorePasskeyModal
        open={showUnlinkStoreModal}
        title="Unlink a Store"
        subtitle="Enter the Store #Code (or name) and its 6-digit Store OTP to cleanly separate two linked stores."
        sourceStoreId={selectedBizId > 0 ? selectedBizId : null}
        mode="unlink"
        confirmLabel="Verify & Unlink Store"
        onClose={() => setShowUnlinkStoreModal(false)}
        onSuccess={() => {
          setShowUnlinkStoreModal(false);
          void loadBusinesses();
        }}
      />

      <ExportModal
        open={Boolean(exportDataset)}
        dataset={exportDataset}
        onClose={() => setExportDataset(null)}
        onExported={(format, count) => {
          notify(`Exported ${count} record(s) as ${format.toUpperCase()}.`, "Export Ready");
        }}
      />

      {Boolean(authStatus?.authenticated) && !isDemoSandbox && (
        <PortalCopilot
          portalScope="store"
          activeTab={activeTab}
          selectedBusinessId={selectedBizId}
          pagePath="/"
        />
      )}
    </div>
  );
}
