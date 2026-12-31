"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE, apiFetch } from "../lib/auth";
import { ConfirmAlertModal, type AlertVariant, type ConfirmDialogOptions } from "./AlertSystem";
import FileUploadDropzone from "./FileUploadDropzone";
import { ButtonLoader, FormSkeleton } from "./Loaders";
import PhoneInput from "./PhoneInput";
import ExportModal from "./ExportModal";
import type { ExportDataset } from "../lib/exportUtils";

interface VoiceCapabilities {
  livekit_configured: boolean;
  livekit_sip_configured?: boolean;
  modal_gpu_configured: boolean;
  africastalking_configured: boolean;
  sip_configured: boolean;
  paystack_configured?: boolean;
  flutterwave_configured?: boolean;
  google_oauth_configured?: boolean;
  google_calendar_connected?: boolean;
  browser_voice_ready: boolean;
}

interface VoiceUsageSummary {
  voice_plan: string;
  calls_this_month: number;
  used_seconds_month: number;
  used_minutes_month: number;
  base_minutes_limit: number;
  bonus_minutes: number;
  total_minutes_limit: number;
  remaining_minutes: number;
  quota_exceeded: boolean;
}

interface VoicePackItem {
  id: string;
  minutes: number;
  amount_ngn: number;
  label: string;
}

interface VoiceTopUpItem {
  id: number;
  provider: string;
  reference: string;
  minutes_purchased: number;
  amount_ngn: number;
  status: string;
  payment_url: string | null;
  created_at: string | null;
}

interface AppointmentItem {
  id: number;
  customer_phone: string;
  customer_name: string;
  service_or_reason: string;
  appointment_date: string;
  appointment_time: string;
  status: "confirmed" | "completed" | "cancelled";
  google_event_id: string | null;
  google_event_link: string | null;
  source_channel: string;
}

interface OutboundCallItem {
  id: number;
  target_phone: string;
  target_name: string;
  purpose: string;
  script_context: string;
  language_mode: string;
  scheduled_for: string | null;
  status: string;
  call_id: number | null;
  last_error: string | null;
}

interface VoiceSettings {
  business_id: number;
  business_name: string;
  assistant_name: string;
  voice_enabled: boolean;
  voice_mode: "pipeline" | "gemini_live";
  language_mode: "auto" | "en_ng" | "pcm" | "yo" | "ig" | "ha";
  stt_provider: "faster_whisper" | "mms_naija" | "gemini" | "deepgram";
  tts_provider: "yarngpt" | "chatterbox" | "edge_nigeria" | "gemini_live" | "browser" | "elevenlabs";
  voice_id: string;
  cloned_voice_url: string | null;
  spoken_greeting: string;
  sip_phone_number: string;
  sip_provider: "africastalking" | "telnyx" | "custom";
  call_recording_enabled: boolean;
  auto_whatsapp_followup: boolean;
  google_calendar_id: string;
  webhook_url: string;
  mcp_servers_json: string;
  industry_preset: string;
  max_call_minutes: number;
  monthly_minutes_limit: number;
  voice_plan?: "starter_free" | "growth" | "pro_sip";
  voice_minutes_bonus?: number;
  whatsapp_calling_enabled?: boolean;
  capabilities?: VoiceCapabilities;
}

interface VoiceCallItem {
  id: number;
  caller_phone: string;
  caller_name: string;
  caller_role: string;
  channel: string;
  direction: string;
  room_name: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number;
  language_detected: string;
  recording_url: string | null;
  summary: string;
  outcome: string;
  drop_reason: string;
  escalation_id: number | null;
  order_id: number | null;
}

interface VoiceTurn {
  role: string;
  text: string;
  timestamp?: string;
  language?: string;
}

interface VoiceCallsSummary {
  total_calls: number;
  avg_duration_seconds: number;
  resolution_rate: number;
  drop_off_rate: number;
  top_language: string;
}

interface VoiceCallsTabProps {
  businessId: number;
  businessName: string;
  isDemoSandbox: boolean;
  onToast: (variant: AlertVariant, title: string, message?: string) => void;
  onTryDemo: () => void;
  onVoiceCountChange?: (count: number) => void;
  onOpenChatThread?: (phone: string) => void;
}

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

export default function VoiceCallsTab({
  businessId,
  businessName,
  isDemoSandbox,
  onToast,
  onTryDemo,
  onVoiceCountChange,
  onOpenChatThread,
}: VoiceCallsTabProps) {
  const [settings, setSettings] = useState<VoiceSettings | null>(null);
  const [loadingSettings, setLoadingSettings] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);
  const [uploadingClone, setUploadingClone] = useState(false);

  const [calls, setCalls] = useState<VoiceCallItem[]>([]);
  const [summary, setSummary] = useState<VoiceCallsSummary>({
    total_calls: 0,
    avg_duration_seconds: 0,
    resolution_rate: 0,
    drop_off_rate: 0,
    top_language: "English",
  });
  const [loadingCalls, setLoadingCalls] = useState(false);
  const [outcomeFilter, setOutcomeFilter] = useState<string>("all");
  const [callSearch, setCallSearch] = useState("");
  const [exportDataset, setExportDataset] = useState<ExportDataset | null>(null);
  const [selectedCallDetail, setSelectedCallDetail] = useState<
    (VoiceCallItem & { transcript: VoiceTurn[] }) | null
  >(null);

  // Live Call Session State
  const [callerPhone, setCallerPhone] = useState("");
  const [callerName, setCallerName] = useState("");
  const [activeCallId, setActiveCallId] = useState<number | null>(null);
  const [activeRoomMode, setActiveRoomMode] = useState<string>("browser_turn");
  const [callSeconds, setCallSeconds] = useState(0);
  const [liveTurns, setLiveTurns] = useState<VoiceTurn[]>([]);
  const [spokenInput, setSpokenInput] = useState("");
  const [startingCall, setStartingCall] = useState(false);
  const [endingCall, setEndingCall] = useState(false);
  const [sendingTurn, setSendingTurn] = useState(false);
  const [listeningMic, setListeningMic] = useState(false);
  const [recordingTurn, setRecordingTurn] = useState(false);
  const [aiSpeaking, setAiSpeaking] = useState(false);
  const [vadHearingSpeech, setVadHearingSpeech] = useState(false);
  const [lastTtsMode, setLastTtsMode] = useState<string>("gemini_audio");
  const [showStudio, setShowStudio] = useState(false);
  const [voiceSubTab, setVoiceSubTab] = useState<"calls" | "appointments" | "outbound" | "billing">("calls");
  const [appointments, setAppointments] = useState<AppointmentItem[]>([]);
  const [updatingApptId, setUpdatingApptId] = useState<number | null>(null);
  const [outboundCalls, setOutboundCalls] = useState<OutboundCallItem[]>([]);
  const [runningOutboundId, setRunningOutboundId] = useState<number | null>(null);
  const [deletingOutboundId, setDeletingOutboundId] = useState<number | null>(null);
  const [outboundBulkText, setOutboundBulkText] = useState("");
  const [outboundPurpose, setOutboundPurpose] = useState("Order or appointment follow-up");
  const [schedulingOutbound, setSchedulingOutbound] = useState(false);
  const [testingModal, setTestingModal] = useState(false);
  const [usage, setUsage] = useState<VoiceUsageSummary | null>(null);
  const [topupPacks, setTopupPacks] = useState<VoicePackItem[]>([]);
  const [topups, setTopups] = useState<VoiceTopUpItem[]>([]);
  const [selectedPackId, setSelectedPackId] = useState("");
  const [topupProvider, setTopupProvider] = useState<"paystack" | "flutterwave">("paystack");
  const [topupEmail, setTopupEmail] = useState("");
  const [startingTopup, setStartingTopup] = useState(false);

  const callRecorderRef = useRef<MediaRecorder | null>(null);
  const callChunksRef = useRef<Blob[]>([]);
  const turnRecorderRef = useRef<MediaRecorder | null>(null);
  const turnChunksRef = useRef<Blob[]>([]);
  const turnStreamRef = useRef<MediaStream | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const activeCallIdRef = useRef<number | null>(null);
  const sendingTurnRef = useRef<boolean>(false);
  const isAiSpeakingRef = useRef<boolean>(false);
  const echoCooldownUntilRef = useRef<number>(0);
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const vadCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    activeCallIdRef.current = activeCallId;
  }, [activeCallId]);

  useEffect(() => {
    sendingTurnRef.current = sendingTurn;
  }, [sendingTurn]);

  useEffect(() => {
    if (activeCallId === null) {
      setCallSeconds(0);
      return;
    }
    const timer = window.setInterval(() => {
      setCallSeconds((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [activeCallId]);

  const loadVoiceData = useCallback(async () => {
    if (isDemoSandbox || !businessId) return;
    setLoadingSettings(true);
    setLoadingCalls(true);
    try {
      const [sRes, cRes, aRes, oRes, uRes] = await Promise.all([
        apiFetch(`/api/v1/businesses/${businessId}/voice/settings`),
        apiFetch(`/api/v1/businesses/${businessId}/voice/calls`),
        apiFetch(`/api/v1/businesses/${businessId}/appointments`),
        apiFetch(`/api/v1/businesses/${businessId}/voice/outbound`),
        apiFetch(`/api/v1/businesses/${businessId}/voice/usage`),
      ]);
      if (sRes.ok) {
        const sData = (await sRes.json()) as VoiceSettings;
        setSettings(sData);
      }
      if (cRes.ok) {
        const cData = await cRes.json();
        const items = Array.isArray(cData.calls) ? (cData.calls as VoiceCallItem[]) : [];
        setCalls(items);
        if (cData.summary) setSummary(cData.summary);
        onVoiceCountChange?.(items.length);
      }
      if (aRes.ok) {
        const aData = await aRes.json();
        setAppointments(Array.isArray(aData.appointments) ? aData.appointments : []);
      }
      if (oRes.ok) {
        const oData = await oRes.json();
        setOutboundCalls(Array.isArray(oData.outbound_calls) ? oData.outbound_calls : []);
      }
      if (uRes.ok) {
        const uData = await uRes.json();
        if (uData.usage) setUsage(uData.usage);
        if (Array.isArray(uData.packs)) {
          setTopupPacks(uData.packs);
          setSelectedPackId((prev) =>
            uData.packs.some((pk: VoicePackItem) => pk.id === prev) ? prev : uData.packs[0]?.id || ""
          );
        }
        if (Array.isArray(uData.topups)) setTopups(uData.topups);
      }
      if (!sRes.ok || !cRes.ok || !aRes.ok || !oRes.ok || !uRes.ok) {
        onToast("error", "Partial Voice Sync", "Some voice sections failed to refresh. Please try again.");
      }
    } catch {
      onToast("error", "Voice Load Failed", "Could not fetch Voice AI settings and calls.");
    } finally {
      setLoadingSettings(false);
      setLoadingCalls(false);
    }
  }, [businessId, isDemoSandbox, onToast, onVoiceCountChange]);

  const handleTestModalConnection = async () => {
    setTestingModal(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/test-modal`, { method: "POST" });
      const data = await res.json();
      if (res.ok && data.ok) {
        onToast("success", "Modal Nigerian GPU Ready", `YarnGPT loaded: ${Boolean(data.status?.yarngpt_loaded)}`);
      } else {
        onToast(
          "info",
          "Modal GPU Not Connected Yet",
          data.detail || "Deploy voice_worker/modal_gpu.py and set MODAL_VOICE_URL on server."
        );
      }
    } catch {
      onToast("error", "Test Failed", "Could not check Modal GPU endpoint.");
    } finally {
      setTestingModal(false);
    }
  };

  const handleUpdateAppointmentStatus = async (apptId: number, status: "confirmed" | "completed" | "cancelled") => {
    if (updatingApptId === apptId) return;
    setUpdatingApptId(apptId);
    try {
      const res = await apiFetch(`/api/v1/appointments/${apptId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (res.ok) {
        setAppointments((prev) => prev.map((a) => (a.id === apptId ? { ...a, status } : a)));
        onToast("success", "Appointment Updated", `Marked as ${status}.`);
      } else {
        const data = await res.json().catch(() => ({}));
        onToast("error", "Update Failed", data.detail || "Could not update appointment status.");
      }
    } catch {
      onToast("error", "Update Failed", "Could not update appointment status.");
    } finally {
      setUpdatingApptId(null);
    }
  };

  const handleScheduleOutboundBulk = async (e: React.FormEvent) => {
    e.preventDefault();
    const lines = outboundBulkText
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    const contacts = lines
      .map((line) => {
        const parts = line.split(",").map((p) => p.trim());
        return {
          phone: parts[0] || "",
          name: parts[1] || "",
          purpose: parts[2] || outboundPurpose.trim() || "Follow-up call",
        };
      })
      .filter((c) => c.phone.length >= 6);
    if (contacts.length === 0) {
      onToast("error", "No Valid Contacts", "Paste lines as: +2348012345678, Customer Name, Follow-up reason");
      return;
    }
    setSchedulingOutbound(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/outbound`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          contacts,
          language_mode: settings?.language_mode || "auto",
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Schedule Failed", data.detail || "Could not schedule outbound calls.");
        return;
      }
      setOutboundBulkText("");
      onToast("success", "Outbound Queue Updated", `Scheduled ${data.scheduled_count} call(s).`);
      loadVoiceData();
    } catch {
      onToast("error", "Network Error", "Failed to schedule outbound calls.");
    } finally {
      setSchedulingOutbound(false);
    }
  };

  const handleRunOutboundNow = async (outboundId: number) => {
    if (runningOutboundId === outboundId) return;
    setRunningOutboundId(outboundId);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/outbound/${outboundId}/run`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Outbound Run Failed", data.detail || "Could not start outbound call.");
        return;
      }
      onToast("info", `Outbound Status: ${data.status}`, data.note || "Session created.");
      loadVoiceData();
    } catch {
      onToast("error", "Error", "Could not run outbound call.");
    } finally {
      setRunningOutboundId(null);
    }
  };

  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogOptions | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);

  const handleDeleteOutbound = async (outboundId: number) => {
    if (deletingOutboundId === outboundId) return;
    setDeletingOutboundId(outboundId);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/outbound/${outboundId}`, {
        method: "DELETE",
      });
      if (res.ok) {
        setOutboundCalls((prev) => prev.filter((o) => o.id !== outboundId));
        onToast("success", "Removed", "Outbound queue item removed.");
      } else {
        const data = await res.json().catch(() => ({}));
        onToast("error", "Delete Failed", data.detail || "Could not delete outbound item.");
      }
    } catch {
      onToast("error", "Delete Failed", "Could not delete outbound item.");
    } finally {
      setDeletingOutboundId(null);
    }
  };

  const handleStartVoiceTopup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!topupEmail.trim() || !topupEmail.includes("@")) {
      onToast("error", "Valid Email Required", "Enter a billing email for Paystack/Flutterwave receipt.");
      return;
    }
    setStartingTopup(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/topup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pack_id: selectedPackId,
          provider: topupProvider,
          email: topupEmail.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Top-Up Unavailable", data.detail || "Could not initialize top-up.");
        return;
      }
      onToast("success", "Checkout Link Ready", `${data.minutes_purchased} minutes pack initialized.`);
      if (data.payment_url && typeof window !== "undefined") {
        window.open(data.payment_url, "_blank", "noopener,noreferrer");
      }
      loadVoiceData();
    } catch {
      onToast("error", "Network Error", "Could not create voice top-up payment link.");
    } finally {
      setStartingTopup(false);
    }
  };

  useEffect(() => {
    loadVoiceData();
  }, [loadVoiceData]);

  const stopActiveAiAudio = useCallback(() => {
    if (activeAudioRef.current) {
      try {
        activeAudioRef.current.pause();
        activeAudioRef.current.currentTime = 0;
      } catch {
        // ignore
      }
      activeAudioRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }
    isAiSpeakingRef.current = false;
    setAiSpeaking(false);
  }, []);

  const speakAiReply = useCallback(
    (replyText: string, audioB64?: string | null, audioMime?: string | null) => {
      if (typeof window === "undefined") return;
      stopActiveAiAudio();

      const markSpeakingDone = () => {
        isAiSpeakingRef.current = false;
        echoCooldownUntilRef.current = Date.now() + 850;
        setAiSpeaking(false);
      };

      if (audioB64) {
        try {
          const audio = new Audio(`data:${audioMime || "audio/wav"};base64,${audioB64}`);
          activeAudioRef.current = audio;
          isAiSpeakingRef.current = true;
          setAiSpeaking(true);
          audio.onended = markSpeakingDone;
          audio.onerror = markSpeakingDone;
          audio.play().catch(() => {
            markSpeakingDone();
          });
          return;
        } catch {
          markSpeakingDone();
        }
      }
      if ("speechSynthesis" in window) {
        try {
          const utter = new SpeechSynthesisUtterance(replyText);
          utter.rate = 1.0;
          utter.pitch = 1.0;
          isAiSpeakingRef.current = true;
          setAiSpeaking(true);
          utter.onend = markSpeakingDone;
          utter.onerror = markSpeakingDone;
          window.speechSynthesis.speak(utter);
        } catch {
          markSpeakingDone();
        }
      }
    },
    [stopActiveAiAudio]
  );

  const pickSupportedAudioMime = (): string => {
    if (typeof MediaRecorder === "undefined") return "";
    const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
    for (const c of candidates) {
      if (MediaRecorder.isTypeSupported(c)) return c;
    }
    return "";
  };

  const submitVoiceTurn = useCallback(
    async (callId: number, payload: { text?: string; audioBlob?: Blob }, silentOnUnclear = false) => {
      setSendingTurn(true);
      sendingTurnRef.current = true;
      try {
        stopActiveAiAudio();
        const form = new FormData();
        form.append("call_id", String(callId));
        form.append("caller_phone", callerPhone.trim() || "+2348000000000");
        if (payload.text) form.append("text", payload.text);
        if (payload.audioBlob) {
          const ext = (payload.audioBlob.type || "").includes("mp4") ? "turn.mp4" : "turn.webm";
          form.append("audio", payload.audioBlob, ext);
        }

        const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/turn`, {
          method: "POST",
          body: form,
        });
        const data = await res.json();
        if (!res.ok) {
          if (silentOnUnclear && res.status === 422) {
            return;
          }
          onToast("error", "Voice Turn Failed", data.detail || "Could not process voice turn.");
          return;
        }
        const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        setLiveTurns((prev) => [
          ...prev,
          { role: "caller", text: data.caller_text, timestamp: now, language: data.detected_language },
          { role: "ai", text: data.reply, timestamp: now, language: data.detected_language },
        ]);
        if (data.tts_mode) setLastTtsMode(data.tts_mode);
        speakAiReply(data.reply, data.audio_base64, data.audio_mime);
      } catch {
        onToast("error", "Voice Turn Error", "Failed to communicate with the AI voice server.");
      } finally {
        setSendingTurn(false);
        sendingTurnRef.current = false;
      }
    },
    [businessId, callerPhone, onToast, speakAiReply, stopActiveAiAudio]
  );

  useEffect(() => {
    if (!selectedCallDetail || confirmDialog) return;
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      setSelectedCallDetail(null);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedCallDetail, confirmDialog]);

  useEffect(() => {
    return () => {
      if (vadCleanupRef.current) {
        vadCleanupRef.current();
        vadCleanupRef.current = null;
      }
      if (turnRecorderRef.current && turnRecorderRef.current.state !== "inactive") {
        try {
          turnRecorderRef.current.stop();
        } catch {
          // ignore
        }
        turnRecorderRef.current = null;
      }
      if (callRecorderRef.current && callRecorderRef.current.state !== "inactive") {
        try {
          callRecorderRef.current.stop();
        } catch {
          // ignore
        }
        callRecorderRef.current = null;
      }
      if (turnStreamRef.current) {
        turnStreamRef.current.getTracks().forEach((t) => t.stop());
        turnStreamRef.current = null;
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
      }
      stopActiveAiAudio();
      setActiveCallId(null);
      setLiveTurns([]);
      setSpokenInput("");
      setSelectedCallDetail(null);
      setSettings(null);
      setCalls([]);
      setAppointments([]);
      setOutboundCalls([]);
      setTopupPacks([]);
      setTopups([]);
    };
  }, [businessId, stopActiveAiAudio]);

  const startLiveCall = async () => {
    if (startingCall) return;
    if (isDemoSandbox) {
      onTryDemo();
      return;
    }
    setStartingCall(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          caller_phone: callerPhone.trim() || "web_test_caller",
          caller_name: callerName.trim(),
          channel: "webrtc",
          direction: "inbound",
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Could Not Start Call", data.detail || "Voice session token request failed.");
        return;
      }
      setActiveCallId(data.call_id);
      setActiveRoomMode(data.mode || "browser_turn");
      if (data.greeting_tts_mode) setLastTtsMode(data.greeting_tts_mode);
      setLiveTurns([{ role: "ai", text: data.greeting, timestamp: "Now", language: "English" }]);
      speakAiReply(data.greeting, data.greeting_audio_base64, data.greeting_audio_mime);

      if (typeof navigator !== "undefined" && navigator.mediaDevices?.getUserMedia) {
        try {
          const stream = await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          });
          streamRef.current = stream;
          callChunksRef.current = [];
          const mime = pickSupportedAudioMime();
          const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
          rec.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) callChunksRef.current.push(ev.data);
          };
          rec.start(1000);
          callRecorderRef.current = rec;
        } catch {
          onToast(
            "info",
            "Microphone Not Active",
            "Mic access was skipped or denied; you can still test spoken turns using text input below."
          );
        }
      }
      onToast("success", "Voice Call Connected", `Room ${data.room_name} is live (${data.mode}).`);
    } catch {
      onToast("error", "Call Connection Error", "Unable to start live voice call.");
    } finally {
      setStartingCall(false);
    }
  };

  const stopHandsFreeVad = useCallback(() => {
    if (vadCleanupRef.current) {
      vadCleanupRef.current();
      vadCleanupRef.current = null;
    }
    setVadHearingSpeech(false);
    setListeningMic(false);
  }, []);

  const toggleContinuousVoiceRecognition = () => {
    if (listeningMic) {
      stopHandsFreeVad();
      return;
    }
    if (!streamRef.current) {
      onToast("error", "No Microphone Stream", "Allow microphone access when starting the call.");
      return;
    }
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) {
      onToast("info", "Use Record Voice Turn", "Your browser does not support Web Audio VAD; use Record Voice Turn.");
      return;
    }

    const vadStream = new MediaStream(streamRef.current.getAudioTracks().map((t) => t.clone()));
    const ctx = new AudioCtx();
    const src = ctx.createMediaStreamSource(vadStream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    src.connect(analyser);
    const dataBuf = new Float32Array(analyser.fftSize);

    let activeVadRec: MediaRecorder | null = null;
    let vadTurnStream: MediaStream | null = null;
    let vadChunks: Blob[] = [];
    let loudStreak = 0;
    let silenceSinceMs = 0;
    let speechStartedAtMs = 0;
    let stopped = false;

    const finishVadRecording = () => {
      if (activeVadRec && activeVadRec.state !== "inactive") {
        activeVadRec.stop();
      }
      loudStreak = 0;
      setVadHearingSpeech(false);
    };

    const interval = window.setInterval(() => {
      if (stopped || activeCallIdRef.current === null) return;
      if (isAiSpeakingRef.current || Date.now() < echoCooldownUntilRef.current || sendingTurnRef.current) {
        if (activeVadRec && activeVadRec.state !== "inactive") {
          vadChunks = [];
          activeVadRec.stop();
        }
        loudStreak = 0;
        setVadHearingSpeech(false);
        return;
      }

      analyser.getFloatTimeDomainData(dataBuf);
      let sumSq = 0;
      for (let i = 0; i < dataBuf.length; i += 1) {
        sumSq += dataBuf[i] * dataBuf[i];
      }
      const rms = Math.sqrt(sumSq / dataBuf.length);
      const isLoud = rms > 0.032;
      const now = Date.now();

      if (!activeVadRec || activeVadRec.state === "inactive") {
        loudStreak = isLoud ? loudStreak + 1 : 0;
        // Require ~360ms (3 consecutive frames) of clear speech so throat clears and clicks do not trigger turns
        if (loudStreak >= 3 && streamRef.current) {
          loudStreak = 0;
          vadChunks = [];
          speechStartedAtMs = now;
          silenceSinceMs = 0;
          vadTurnStream = new MediaStream(streamRef.current.getAudioTracks().map((t) => t.clone()));
          const mime = pickSupportedAudioMime();
          const rec = mime ? new MediaRecorder(vadTurnStream, { mimeType: mime }) : new MediaRecorder(vadTurnStream);
          rec.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) vadChunks.push(ev.data);
          };
          rec.onstop = () => {
            const finalMime = rec.mimeType || mime || "audio/webm";
            const chunksCopy = vadChunks.slice();
            const spokenDurationMs = Date.now() - speechStartedAtMs;
            vadChunks = [];
            if (vadTurnStream) {
              vadTurnStream.getTracks().forEach((tr) => tr.stop());
              vadTurnStream = null;
            }
            const blob = new Blob(chunksCopy, { type: finalMime });
            if (
              !stopped &&
              spokenDurationMs >= 700 &&
              blob.size > 2500 &&
              activeCallIdRef.current !== null &&
              !isAiSpeakingRef.current
            ) {
              submitVoiceTurn(activeCallIdRef.current, { audioBlob: blob }, true);
            }
          };
          rec.start(250);
          activeVadRec = rec;
          setVadHearingSpeech(true);
        }
      } else {
        if (isLoud) {
          silenceSinceMs = 0;
        } else {
          if (silenceSinceMs === 0) silenceSinceMs = now;
          // Wait 2.0s after caller finishes speaking so natural mid-sentence pauses are not cut off
          if (now - silenceSinceMs >= 2000 || now - speechStartedAtMs >= 15000) {
            finishVadRecording();
          }
        }
      }
    }, 120);

    vadCleanupRef.current = () => {
      stopped = true;
      window.clearInterval(interval);
      if (activeVadRec && activeVadRec.state !== "inactive") {
        vadChunks = [];
        activeVadRec.stop();
      }
      vadStream.getTracks().forEach((t) => t.stop());
      ctx.close().catch(() => {});
    };
    setListeningMic(true);
  };

  const toggleAudioClipTurn = async () => {
    if (activeCallId === null) return;
    if (recordingTurn && turnRecorderRef.current) {
      turnRecorderRef.current.stop();
      setRecordingTurn(false);
      return;
    }
    stopActiveAiAudio();
    if (!streamRef.current) {
      onToast("error", "No Microphone Stream", "Allow microphone access first or type your spoken test line.");
      return;
    }
    turnChunksRef.current = [];
    const cloned = new MediaStream(streamRef.current.getAudioTracks().map((t) => t.clone()));
    turnStreamRef.current = cloned;
    const mime = pickSupportedAudioMime();
    const turnRec = mime ? new MediaRecorder(cloned, { mimeType: mime }) : new MediaRecorder(cloned);
    turnRec.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) turnChunksRef.current.push(ev.data);
    };
    turnRec.onstop = () => {
      const finalMime = turnRec.mimeType || mime || "audio/webm";
      const blob = new Blob(turnChunksRef.current, { type: finalMime });
      if (turnStreamRef.current) {
        turnStreamRef.current.getTracks().forEach((t) => t.stop());
        turnStreamRef.current = null;
      }
      if (blob.size > 0 && activeCallIdRef.current !== null) {
        submitVoiceTurn(activeCallIdRef.current, { audioBlob: blob });
      }
    };
    turnRec.start(250);
    turnRecorderRef.current = turnRec;
    setRecordingTurn(true);
  };

  const endLiveCall = async () => {
    if (activeCallId === null || endingCall) return;
    setEndingCall(true);
    const closingCallId = activeCallId;
    const elapsed = callSeconds;
    stopHandsFreeVad();
    stopActiveAiAudio();
    if (turnRecorderRef.current && turnRecorderRef.current.state !== "inactive") {
      turnRecorderRef.current.stop();
    }
    setRecordingTurn(false);

    let recordedBlob: Blob | null = null;
    let recordedExt = "webm";
    if (callRecorderRef.current && callRecorderRef.current.state !== "inactive") {
      const r = callRecorderRef.current;
      const mimeType = r.mimeType || pickSupportedAudioMime() || "audio/webm";
      if (mimeType.includes("mp4") || mimeType.includes("aac")) recordedExt = "m4a";
      else if (mimeType.includes("ogg")) recordedExt = "ogg";
      await new Promise<void>((resolve) => {
        r.onstop = () => resolve();
        r.stop();
      });
      if (callChunksRef.current.length > 0) {
        recordedBlob = new Blob(callChunksRef.current, { type: mimeType });
      }
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    callRecorderRef.current = null;

    setActiveCallId(null);
    try {
      const form = new FormData();
      form.append("duration_seconds", String(elapsed));
      if (recordedBlob) {
        form.append("recording", recordedBlob, `call_${closingCallId}.${recordedExt}`);
      }
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/calls/${closingCallId}/end`, {
        method: "POST",
        body: form,
      });
      if (res.ok) {
        onToast("success", "Call Saved & Summarized", "Recording, transcript, and analytics updated.");
        loadVoiceData();
      } else {
        const data = await res.json().catch(() => ({}));
        onToast("error", "Save Failed", data.detail || "Could not finalize call recording.");
      }
    } catch {
      onToast("error", "Save Failed", "Could not finalize call recording.");
    } finally {
      setEndingCall(false);
    }
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!settings) return;
    setSavingSettings(true);
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(settings),
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Save Failed", data.detail || "Could not update Voice AI settings.");
        return;
      }
      setSettings(data);
      onToast("success", "Voice Settings Saved", "Language, voice cloning, and tool integrations updated.");
    } catch {
      onToast("error", "Network Error", "Could not save Voice AI settings.");
    } finally {
      setSavingSettings(false);
    }
  };

  const handleUploadCloneSample = async (file: File) => {
    setUploadingClone(true);
    try {
      const form = new FormData();
      form.append("audio", file);
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/clone-sample`, {
        method: "POST",
        body: form,
      });
      const data = await res.json();
      if (!res.ok) {
        onToast("error", "Voice Sample Upload Failed", data.detail || "Upload failed.");
        return;
      }
      setSettings((prev) =>
        prev ? { ...prev, cloned_voice_url: data.cloned_voice_url, tts_provider: "chatterbox" } : prev
      );
      onToast("success", "Voice Sample Uploaded", "Chatterbox zero-shot voice cloning enabled.");
    } catch {
      onToast("error", "Upload Error", "Could not upload voice clone sample.");
    } finally {
      setUploadingClone(false);
    }
  };

  const openCallDetails = async (callId: number) => {
    try {
      const res = await apiFetch(`/api/v1/businesses/${businessId}/voice/calls/${callId}`);
      if (res.ok) {
        setSelectedCallDetail(await res.json());
      } else {
        const data = await res.json().catch(() => ({}));
        onToast("error", "Load Failed", data.detail || "Failed to load call transcript.");
      }
    } catch {
      onToast("error", "Error", "Failed to load call transcript.");
    }
  };

  if (isDemoSandbox) {
    return (
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-8 text-center">
        <h3 className="text-lg font-extrabold text-gray-900 dark:text-white mb-2">
          Voice AI &amp; Calls Requires Workspace Login
        </h3>
        <p className="text-sm text-gray-600 dark:text-slate-300 max-w-md mx-auto mb-5">
          Unlock or sign in to configure Nigerian languages, test live voice calls, clone voices, and inspect call transcripts.
        </p>
        <button
          type="button"
          onClick={onTryDemo}
          className="px-4 py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
        >
          Back to Demo Chat
        </button>
      </div>
    );
  }

  const filteredCalls = calls.filter((c) => {
    if (outcomeFilter !== "all" && c.outcome !== outcomeFilter) return false;
    if (callSearch.trim()) {
      const q = callSearch.toLowerCase();
      return (
        c.caller_phone.toLowerCase().includes(q) ||
        c.caller_name.toLowerCase().includes(q) ||
        c.summary.toLowerCase().includes(q) ||
        c.language_detected.toLowerCase().includes(q)
      );
    }
    return true;
  });

  const caps = settings?.capabilities;

  return (
    <div className="space-y-5">
      {/* Live Capabilities & Quick KPIs */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
          <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">Total Calls</div>
          <div className="text-xl font-extrabold text-gray-900 dark:text-white mt-0.5">{summary.total_calls}</div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
          <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">Resolution Rate</div>
          <div className="text-xl font-extrabold text-emerald-600 dark:text-emerald-400 mt-0.5">
            {summary.resolution_rate}%
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
          <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">Drop-Off Rate</div>
          <div className="text-xl font-extrabold text-amber-600 dark:text-amber-400 mt-0.5">
            {summary.drop_off_rate}%
          </div>
        </div>
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
          <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">Avg Duration</div>
          <div className="text-xl font-extrabold text-gray-900 dark:text-white mt-0.5">
            {formatDuration(summary.avg_duration_seconds)}
          </div>
        </div>
        <div className="col-span-2 sm:col-span-1 bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-3.5">
          <div className="text-[11px] font-semibold text-gray-500 dark:text-slate-400">Top Language</div>
          <div className="text-sm font-extrabold text-indigo-600 dark:text-indigo-400 mt-1.5 truncate">
            {summary.top_language}
          </div>
        </div>
      </div>

      {/* Live "Talk to AI" Browser Call Tester */}
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-extrabold text-gray-900 dark:text-white">
              Live Voice Call Tester ({businessName})
            </h2>
            <p className="text-xs text-gray-500 dark:text-slate-400">
              Test live voice conversations in Nigerian English, Pidgin, Yoruba, Igbo, or Hausa using your store&apos;s live data.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold">
            <span className="px-2.5 py-1 rounded-full bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
              Web Voice Ready
            </span>
            <span
              className={`px-2.5 py-1 rounded-full border ${
                caps?.livekit_configured
                  ? "bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border-indigo-200 dark:border-indigo-800"
                  : "bg-gray-50 dark:bg-slate-800 text-gray-600 dark:text-slate-300 border-gray-200 dark:border-slate-700"
              }`}
            >
              {caps?.livekit_configured ? "LiveKit Connected" : "LiveKit Env Optional"}
            </span>
            <span
              className={`px-2.5 py-1 rounded-full border ${
                caps?.modal_gpu_configured
                  ? "bg-purple-50 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border-purple-200 dark:border-purple-800"
                  : "bg-sky-50 dark:bg-sky-950/60 text-sky-700 dark:text-sky-300 border-sky-200 dark:border-sky-800"
              }`}
            >
              {caps?.modal_gpu_configured ? "Modal Nigerian GPU" : "Gemini Natural Audio"}
            </span>
            <button
              type="button"
              onClick={() => setShowStudio((v) => !v)}
              className="px-3 py-1 rounded-xl bg-gray-100 dark:bg-slate-800 text-gray-800 dark:text-white hover:bg-gray-200 dark:hover:bg-slate-700 cursor-pointer"
            >
              {showStudio ? "Hide Voice Studio" : "Configure Voices & Tools"}
            </button>
          </div>
        </div>

        {activeCallId === null ? (
          <div className="grid grid-cols-1 sm:grid-cols-12 gap-3 items-end">
            <div className="sm:col-span-5">
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Caller Phone (optional: tests Customer vs. Staff/Owner role)
              </label>
              <PhoneInput
                value={callerPhone}
                onChange={(val) => setCallerPhone(val)}
                placeholder="8012345678"
              />
            </div>
            <div className="sm:col-span-4">
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Caller Name (optional)
              </label>
              <input
                type="text"
                value={callerName}
                onChange={(e) => setCallerName(e.target.value)}
                placeholder="e.g. Tunde"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
            <div className="sm:col-span-3 flex items-center gap-2">
              <button
                type="button"
                onClick={startLiveCall}
                disabled={loadingSettings || startingCall}
                className="flex-1 px-4 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-50"
              >
                <ButtonLoader busy={startingCall} busyText="Connecting..." idleText="Start Live Voice Call" />
              </button>
            </div>
          </div>
        ) : (
          <div className="rounded-2xl border border-emerald-200 dark:border-emerald-800 bg-emerald-50/40 dark:bg-emerald-950/20 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="inline-block w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse" />
                <span className="text-xs font-extrabold text-gray-900 dark:text-white">
                  Live Call #{activeCallId} ({activeRoomMode})
                </span>
                <span className="text-xs font-mono px-2 py-0.5 rounded-lg bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700">
                  {formatDuration(callSeconds)}
                </span>
                <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-700 text-gray-700 dark:text-slate-200">
                  {aiSpeaking
                    ? "AI Speaking (Echo Guard On)"
                    : sendingTurn
                      ? "AI Thinking..."
                      : vadHearingSpeech
                        ? "Hearing Speech..."
                        : recordingTurn
                          ? "Recording Turn..."
                          : listeningMic
                            ? "Listening (Auto-VAD)"
                            : lastTtsMode === "modal_audio"
                              ? "Modal Nigerian Voice"
                              : lastTtsMode === "edge_nigeria"
                                ? "Nigerian Neural Voice ($0)"
                                : lastTtsMode === "gemini_audio"
                                  ? "Gemini Voice"
                                  : "Browser Voice Fallback"}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={toggleContinuousVoiceRecognition}
                  className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                    listeningMic
                      ? "bg-indigo-600 text-white"
                      : "bg-white dark:bg-slate-800 text-gray-800 dark:text-white border border-gray-300 dark:border-slate-700"
                  }`}
                >
                  {listeningMic ? "Live Mic On (Hands-Free)" : "Hands-Free Mic"}
                </button>
                <button
                  type="button"
                  onClick={toggleAudioClipTurn}
                  disabled={sendingTurn}
                  className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer ${
                    recordingTurn
                      ? "bg-amber-600 text-white"
                      : "bg-white dark:bg-slate-800 text-gray-800 dark:text-white border border-gray-300 dark:border-slate-700"
                  }`}
                >
                  {recordingTurn ? "Stop & Send Audio" : "Record Voice Turn"}
                </button>
                <button
                  type="button"
                  disabled={endingCall}
                  onClick={endLiveCall}
                  className="px-3.5 py-1.5 rounded-xl text-xs font-extrabold bg-rose-600 hover:bg-rose-700 text-white cursor-pointer disabled:opacity-60"
                >
                  <ButtonLoader busy={endingCall} busyText="Saving..." idleText="End Call & Save" />
                </button>
              </div>
            </div>

            <div className="max-h-52 overflow-y-auto space-y-2 bg-white dark:bg-slate-900 rounded-xl p-3 border border-gray-200 dark:border-slate-800">
              {liveTurns.map((t, idx) => (
                <div
                  key={idx}
                  className={`text-xs p-2 rounded-xl ${
                    t.role === "caller"
                      ? "bg-indigo-50 dark:bg-indigo-950/40 text-gray-900 dark:text-white ml-6"
                      : "bg-gray-50 dark:bg-slate-800 text-gray-800 dark:text-slate-100 mr-6"
                  }`}
                >
                  <span className="font-bold uppercase text-[10px] mr-1.5">
                    {t.role === "caller" ? "Caller" : "AI"}
                  </span>
                  {t.text}
                </div>
              ))}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!spokenInput.trim() || sendingTurn) return;
                const txt = spokenInput.trim();
                setSpokenInput("");
                submitVoiceTurn(activeCallId, { text: txt });
              }}
              className="flex items-center gap-2"
            >
              <input
                type="text"
                value={spokenInput}
                onChange={(e) => setSpokenInput(e.target.value)}
                placeholder="Fallback text input if testing without a mic (e.g. Bawo ni, se Bulb wa?)"
                className="flex-1 bg-white dark:bg-slate-900 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
              <button
                type="submit"
                disabled={sendingTurn || !spokenInput.trim()}
                className="px-4 py-2 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 cursor-pointer"
              >
                {sendingTurn ? "AI Thinking..." : "Send Turn"}
              </button>
            </form>
          </div>
        )}
      </div>

      {/* Voice Studio, Cloning & Integrations Form */}
      {showStudio && !settings && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3">
          {loadingSettings ? (
            <FormSkeleton lines={4} label="Loading Voice Studio settings..." />
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-gray-600 dark:text-slate-300">
              <span>Voice Studio configuration could not be loaded yet.</span>
              <button
                type="button"
                onClick={() => void loadVoiceData()}
                className="px-3 py-1.5 rounded-xl bg-emerald-600 text-white font-bold cursor-pointer"
              >
                Retry Load
              </button>
            </div>
          )}
        </div>
      )}
      {showStudio && settings && (
        <form
          onSubmit={handleSaveSettings}
          className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                Voice Studio, Cloning &amp; Telephony Integrations
              </h3>
              <p className="text-xs text-gray-500 dark:text-slate-400">
                Configure Nigerian languages, zero-shot voice cloning, Africa&apos;s Talking SIP, Google Calendar, webhooks, and MCP tools.
              </p>
            </div>
            <label className="inline-flex items-center gap-2 text-xs font-bold text-gray-800 dark:text-white cursor-pointer">
              <input
                type="checkbox"
                checked={settings.voice_enabled}
                onChange={(e) => setSettings({ ...settings, voice_enabled: e.target.checked })}
                className="rounded"
              />
              Voice AI Enabled
            </label>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Language Mode
              </label>
              <select
                value={settings.language_mode}
                onChange={(e) =>
                  setSettings({ ...settings, language_mode: e.target.value as VoiceSettings["language_mode"] })
                }
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              >
                <option value="auto">Auto-Detect (All Nigerian Languages)</option>
                <option value="en_ng">Nigerian English</option>
                <option value="pcm">Nigerian Pidgin</option>
                <option value="yo">Yoruba</option>
                <option value="ig">Igbo</option>
                <option value="ha">Hausa</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Voice TTS Provider
              </label>
              <select
                value={settings.tts_provider}
                onChange={(e) =>
                  setSettings({ ...settings, tts_provider: e.target.value as VoiceSettings["tts_provider"] })
                }
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              >
                <option value="yarngpt">YarnGPT (Nigerian Voices / Modal GPU)</option>
                <option value="edge_nigeria">Nigerian Neural Voice ($0 Unlimited)</option>
                <option value="chatterbox">Chatterbox (MIT Voice Cloning)</option>
                <option value="gemini_live">Gemini Live Audio</option>
                <option value="browser">Browser Speech ($0 Fallback)</option>
                <option value="elevenlabs">ElevenLabs</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Industry Workflow Preset
              </label>
              <select
                value={settings.industry_preset}
                onChange={(e) => setSettings({ ...settings, industry_preset: e.target.value })}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              >
                <option value="auto">Auto (Match Business Profile)</option>
                <option value="ecommerce">E-commerce &amp; Retail</option>
                <option value="healthcare">Hospitals &amp; Clinics</option>
                <option value="real_estate">Real Estate</option>
                <option value="insurance">Insurance</option>
                <option value="fintech">Banks &amp; Fintechs</option>
                <option value="logistics">Logistics</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Spoken Call Greeting
              </label>
              <input
                type="text"
                value={settings.spoken_greeting}
                onChange={(e) => setSettings({ ...settings, spoken_greeting: e.target.value })}
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1.5">
                Voice Clone Reference Sample (5-10s WAV/MP3)
              </label>
              <div className="space-y-2">
                <FileUploadDropzone
                  kind="audio"
                  accept="audio/*"
                  compact
                  file={null}
                  disabled={uploadingClone}
                  title={uploadingClone ? "Uploading reference voice sample..." : "Choose or drop WAV/MP3 voice sample"}
                  subtitle="5-10 second clear spoken sample to clone voice tone"
                  onFileSelect={(f) => {
                    if (f) handleUploadCloneSample(f);
                  }}
                />
                {settings.cloned_voice_url && (
                  <div className="flex items-center gap-2 rounded-xl bg-gray-50 dark:bg-slate-800/60 border border-gray-200 dark:border-slate-700 px-3 py-1.5">
                    <span className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 shrink-0">Active Sample:</span>
                    <audio controls src={settings.cloned_voice_url} className="h-8 flex-1 min-w-0" />
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Africa&apos;s Talking / SIP +234 Number
              </label>
              <input
                type="text"
                value={settings.sip_phone_number}
                onChange={(e) => setSettings({ ...settings, sip_phone_number: e.target.value })}
                placeholder="+234..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                Google Calendar ID (Bookings)
              </label>
              <input
                type="text"
                value={settings.google_calendar_id}
                onChange={(e) => setSettings({ ...settings, google_calendar_id: e.target.value })}
                placeholder="primary or calendar-id@group.calendar.google.com"
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                CRM / Post-Call Webhook URL
              </label>
              <input
                type="text"
                value={settings.webhook_url}
                onChange={(e) => setSettings({ ...settings, webhook_url: e.target.value })}
                placeholder="https://..."
                className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
              />
            </div>
          </div>

          <div>
            <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
              <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300">
                MCP / External Tool Servers (JSON Array)
              </label>
              <button
                type="button"
                onClick={handleTestModalConnection}
                disabled={testingModal}
                className="text-[11px] font-bold text-purple-600 dark:text-purple-400 hover:underline cursor-pointer"
              >
                {testingModal ? "Checking Modal..." : "Test Modal Nigerian GPU"}
              </button>
            </div>
            <textarea
              rows={2}
              value={settings.mcp_servers_json}
              onChange={(e) => setSettings({ ...settings, mcp_servers_json: e.target.value })}
              placeholder='[{"name": "clinic_emr", "url": "https://api.example.com/mcp"}]'
              className="w-full font-mono bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-[11px] text-gray-900 dark:text-white"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-4 text-xs font-semibold text-gray-700 dark:text-slate-200">
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.call_recording_enabled}
                  onChange={(e) => setSettings({ ...settings, call_recording_enabled: e.target.checked })}
                />
                Record Calls
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.auto_whatsapp_followup}
                  onChange={(e) => setSettings({ ...settings, auto_whatsapp_followup: e.target.checked })}
                />
                Auto WhatsApp Follow-Up After Call
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(settings.whatsapp_calling_enabled)}
                  onChange={(e) => setSettings({ ...settings, whatsapp_calling_enabled: e.target.checked })}
                />
                WhatsApp Calling API (Inbound Calls)
              </label>
            </div>
            <button
              type="submit"
              disabled={savingSettings}
              className="px-4 py-2 rounded-xl text-xs font-extrabold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-60 cursor-pointer"
            >
              <ButtonLoader busy={savingSettings} busyText="Saving Settings..." idleText="Save Voice Settings" />
            </button>
          </div>
        </form>
      )}

      {/* Sub-navigation: Calls vs Bookings vs Outbound vs Billing */}
      <div className="flex flex-wrap items-center gap-2">
        {[
          { id: "calls" as const, label: `Call Recordings & Analytics (${calls.length})` },
          { id: "appointments" as const, label: `Appointments & Bookings (${appointments.length})` },
          { id: "outbound" as const, label: `Outbound Follow-Ups (${outboundCalls.length})` },
          { id: "billing" as const, label: "Telephony, SIP & Billing" },
        ].map((sub) => (
          <button
            key={sub.id}
            type="button"
            onClick={() => setVoiceSubTab(sub.id)}
            className={`px-3.5 py-1.5 rounded-xl text-xs font-bold cursor-pointer border ${
              voiceSubTab === sub.id
                ? "bg-indigo-600 text-white border-indigo-600"
                : "bg-white dark:bg-slate-900 text-gray-700 dark:text-slate-200 border-gray-200 dark:border-slate-800"
            }`}
          >
            {sub.label}
          </button>
        ))}
      </div>

      {/* Call History, Replay & Analytics */}
      {voiceSubTab === "calls" && (
      <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
            Call Recordings, Transcripts &amp; Outcomes
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={callSearch}
              onChange={(e) => setCallSearch(e.target.value)}
              placeholder="Search caller, summary, language..."
              className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs text-gray-900 dark:text-white"
            />
            <select
              value={outcomeFilter}
              onChange={(e) => setOutcomeFilter(e.target.value)}
              className="bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-2.5 py-1.5 text-xs text-gray-900 dark:text-white"
            >
              <option value="all">All Outcomes</option>
              <option value="order_created">Order Created</option>
              <option value="booked">Booked</option>
              <option value="resolved">Resolved</option>
              <option value="escalated">Escalated</option>
              <option value="dropped">Dropped</option>
            </select>
            <button
              type="button"
              disabled={filteredCalls.length === 0}
              onClick={() =>
                setExportDataset({
                  title: `Voice Calls — ${businessName}`,
                  filenameBase: `whatsflow_voice_calls_${businessId}`,
                  sheetName: "Voice Calls",
                  rows: filteredCalls,
                  columns: [
                    { header: "Caller", accessor: (c: VoiceCallItem) => c.caller_name || "Unknown", width: 16 },
                    { header: "Phone", accessor: (c: VoiceCallItem) => c.caller_phone, width: 15 },
                    { header: "Role", accessor: (c: VoiceCallItem) => c.caller_role, width: 10 },
                    { header: "Language", accessor: (c: VoiceCallItem) => c.language_detected, width: 12 },
                    { header: "Outcome", accessor: (c: VoiceCallItem) => c.outcome.replace(/_/g, " "), width: 14 },
                    { header: "Duration", accessor: (c: VoiceCallItem) => formatDuration(c.duration_seconds), width: 10 },
                    { header: "Summary", accessor: (c: VoiceCallItem) => c.summary || "", width: 32 },
                    { header: "Started At", accessor: (c: VoiceCallItem) => c.started_at ? new Date(c.started_at).toLocaleString() : "", width: 18 },
                  ],
                })
              }
              className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-40"
            >
              Export
            </button>
            <button
              type="button"
              onClick={loadVoiceData}
              disabled={loadingCalls}
              className="px-3 py-1.5 rounded-xl text-xs font-semibold bg-gray-100 dark:bg-slate-800 text-gray-800 dark:text-white cursor-pointer disabled:opacity-60"
            >
              <ButtonLoader busy={loadingCalls} busyText="Refreshing..." idleText="Refresh" />
            </button>
          </div>
        </div>

        {filteredCalls.length === 0 ? (
          <div className="text-center py-8 text-xs text-gray-500 dark:text-slate-400">
            No voice calls recorded yet for this filter. Click &quot;Start Live Voice Call&quot; above to run a live call test.
          </div>
        ) : (
          <div className="space-y-2">
            {filteredCalls.map((call) => (
              <div
                key={call.id}
                onClick={() => openCallDetails(call.id)}
                className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl border border-gray-200 dark:border-slate-800 hover:bg-gray-50 dark:hover:bg-slate-800/60 cursor-pointer"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-bold text-gray-900 dark:text-white">
                      {call.caller_name || call.caller_phone}
                    </span>
                    <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-300 capitalize">
                      {call.caller_role}
                    </span>
                    <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300">
                      {call.language_detected}
                    </span>
                    <span
                      className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                        call.outcome === "dropped"
                          ? "bg-rose-50 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300"
                          : "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300"
                      }`}
                    >
                      {call.outcome.replace(/_/g, " ")}
                    </span>
                  </div>
                  <p className="text-xs text-gray-600 dark:text-slate-300 mt-1 truncate">
                    {call.summary || "Live voice call session"}
                  </p>
                </div>
                <div className="flex items-center gap-3 text-xs text-gray-500 dark:text-slate-400">
                  <span>{formatDuration(call.duration_seconds)}</span>
                  <span className="font-semibold text-indigo-600 dark:text-indigo-400">Inspect</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      )}

      {/* Appointments & Bookings View */}
      {voiceSubTab === "appointments" && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                AI-Booked Appointments &amp; Site Visits
              </h3>
              <p className="text-xs text-gray-500 dark:text-slate-400">
                Ask the voice or WhatsApp AI to check open slots and book an appointment (syncs to Google Calendar when connected).
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={appointments.length === 0}
                onClick={() =>
                  setExportDataset({
                    title: `Appointments & Bookings — ${businessName}`,
                    filenameBase: `whatsflow_appointments_${businessId}`,
                    sheetName: "Appointments",
                    rows: appointments,
                    columns: [
                      { header: "Customer", accessor: (a: AppointmentItem) => a.customer_name || "Unknown", width: 16 },
                      { header: "Phone", accessor: (a: AppointmentItem) => a.customer_phone, width: 15 },
                      { header: "Date", accessor: (a: AppointmentItem) => a.appointment_date, width: 12 },
                      { header: "Time", accessor: (a: AppointmentItem) => a.appointment_time, width: 10 },
                      { header: "Service / Reason", accessor: (a: AppointmentItem) => a.service_or_reason, width: 28 },
                      { header: "Status", accessor: (a: AppointmentItem) => a.status, width: 12 },
                      { header: "Channel", accessor: (a: AppointmentItem) => a.source_channel || "", width: 12 },
                    ],
                  })
                }
                className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-40"
              >
                Export
              </button>
              <span className="text-[11px] font-semibold px-2.5 py-1 rounded-full bg-gray-100 dark:bg-slate-800 text-gray-700 dark:text-slate-300">
                {caps?.google_calendar_connected ? "Google Calendar Synced" : "Built-In Calendar Ledger Active"}
              </span>
            </div>
          </div>
          {appointments.length === 0 ? (
            <div className="text-center py-8 text-xs text-gray-500 dark:text-slate-400">
              No appointments booked yet. Try saying &quot;Book an inspection or appointment for tomorrow at 2 PM&quot; during a live call.
            </div>
          ) : (
            <div className="space-y-2">
              {appointments.map((appt) => (
                <div
                  key={appt.id}
                  className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl border border-gray-200 dark:border-slate-800"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-bold text-gray-900 dark:text-white">
                        {appt.customer_name || appt.customer_phone}
                      </span>
                      <span className="text-[11px] font-semibold text-indigo-600 dark:text-indigo-400">
                        {appt.appointment_date} at {appt.appointment_time}
                      </span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-gray-100 dark:bg-slate-800 capitalize">
                        {appt.status}
                      </span>
                    </div>
                    <p className="text-xs text-gray-600 dark:text-slate-300 mt-0.5">
                      {appt.service_or_reason} ({appt.customer_phone})
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {appt.status !== "completed" && (
                      <button
                        type="button"
                        disabled={updatingApptId === appt.id}
                        onClick={() => handleUpdateAppointmentStatus(appt.id, "completed")}
                        className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 cursor-pointer disabled:opacity-50"
                      >
                        <ButtonLoader busy={updatingApptId === appt.id} busyText="Updating..." idleText="Complete" />
                      </button>
                    )}
                    {appt.status !== "cancelled" && (
                      <button
                        type="button"
                        disabled={updatingApptId === appt.id}
                        onClick={() =>
                          setConfirmDialog({
                            variant: "danger",
                            title: "Cancel Appointment?",
                            message: `Mark appointment for ${appt.customer_name || appt.customer_phone} (${appt.appointment_date} at ${appt.appointment_time}) as cancelled?`,
                            confirmLabel: "Yes, Cancel Appointment",
                            onConfirm: async () => handleUpdateAppointmentStatus(appt.id, "cancelled"),
                          })
                        }
                        className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300 cursor-pointer disabled:opacity-50"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Outbound Scheduled Follow-Up & Reminder Calls */}
      {voiceSubTab === "outbound" && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                Outbound Lead Follow-Up &amp; Reminder Calls
              </h3>
              <p className="text-xs text-gray-500 dark:text-slate-400">
                Paste contacts (`+23480..., Name, Reason` one per line) to queue AI follow-up or appointment reminder calls.
              </p>
            </div>
            <button
              type="button"
              disabled={outboundCalls.length === 0}
              onClick={() =>
                setExportDataset({
                  title: `Outbound Follow-Up Queue — ${businessName}`,
                  filenameBase: `whatsflow_outbound_calls_${businessId}`,
                  sheetName: "Outbound Queue",
                  rows: outboundCalls,
                  columns: [
                    { header: "Contact Name", accessor: (ob: OutboundCallItem) => ob.target_name || "Unknown", width: 16 },
                    { header: "Phone", accessor: (ob: OutboundCallItem) => ob.target_phone, width: 15 },
                    { header: "Purpose", accessor: (ob: OutboundCallItem) => ob.purpose, width: 28 },
                    { header: "Status", accessor: (ob: OutboundCallItem) => ob.status, width: 12 },
                    { header: "Scheduled For", accessor: (ob: OutboundCallItem) => ob.scheduled_for || "Immediate", width: 16 },
                    { header: "Last Error", accessor: (ob: OutboundCallItem) => ob.last_error || "", width: 22 },
                  ],
                })
              }
              className="px-3 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer disabled:opacity-40"
            >
              Export Queue
            </button>
          </div>
          <form onSubmit={handleScheduleOutboundBulk} className="space-y-2.5">
            <input
              type="text"
              value={outboundPurpose}
              onChange={(e) => setOutboundPurpose(e.target.value)}
              placeholder="Default call purpose (e.g. Clinic reminder / Real estate follow-up)"
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
            />
            <textarea
              rows={3}
              value={outboundBulkText}
              onChange={(e) => setOutboundBulkText(e.target.value)}
              placeholder={"+2348099991111, Tunde, Confirm Bulb order\n+2348022223333, Ada, Site inspection reminder"}
              className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs font-mono text-gray-900 dark:text-white"
            />
            <button
              type="submit"
              disabled={schedulingOutbound}
              className="px-4 py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 cursor-pointer"
            >
              {schedulingOutbound ? "Scheduling..." : "Schedule Outbound Calls"}
            </button>
          </form>

          {outboundCalls.length === 0 ? (
            <div className="text-center py-6 text-xs text-gray-500 dark:text-slate-400">
              No outbound calls queued yet.
            </div>
          ) : (
            <div className="space-y-2">
              {outboundCalls.map((ob) => (
                <div
                  key={ob.id}
                  className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl border border-gray-200 dark:border-slate-800"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-bold text-gray-900 dark:text-white">
                        {ob.target_name || ob.target_phone}
                      </span>
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300">
                        {ob.status}
                      </span>
                    </div>
                    <p className="text-xs text-gray-600 dark:text-slate-300 mt-0.5">
                      {ob.target_phone} | {ob.purpose}
                    </p>
                    {ob.last_error && (
                      <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-0.5">{ob.last_error}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={runningOutboundId === ob.id}
                      onClick={() =>
                        setConfirmDialog({
                          variant: "warning",
                          title: "Trigger Outbound Call Now?",
                          message: `Place an immediate outbound AI voice call to ${ob.target_name || ob.target_phone} (${ob.target_phone})?`,
                          confirmLabel: "Yes, Call Now",
                          onConfirm: async () => handleRunOutboundNow(ob.id),
                        })
                      }
                      className="px-3 py-1 rounded-lg text-[11px] font-bold bg-indigo-600 text-white cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={runningOutboundId === ob.id} busyText="Calling..." idleText="Trigger Now" />
                    </button>
                    <button
                      type="button"
                      disabled={deletingOutboundId === ob.id}
                      onClick={() =>
                        setConfirmDialog({
                          variant: "danger",
                          title: "Remove Scheduled Call?",
                          message: `Are you sure you want to remove outbound queue item #${ob.id} (${ob.target_name || ob.target_phone})?`,
                          confirmLabel: "Yes, Remove",
                          onConfirm: async () => handleDeleteOutbound(ob.id),
                        })
                      }
                      className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300 cursor-pointer disabled:opacity-50"
                    >
                      <ButtonLoader busy={deletingOutboundId === ob.id} busyText="Removing..." idleText="Remove" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Telephony, SIP & Billing View */}
      {voiceSubTab === "billing" && (
        <div className="space-y-4">
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                  Monthly Voice Usage &amp; Quota Metering
                </h3>
                <p className="text-xs text-gray-500 dark:text-slate-400">
                  Tracks live call minutes consumed this month across WebRTC, +234 SIP, and WhatsApp calls.
                </p>
              </div>
              <span className="text-[11px] font-bold px-2.5 py-1 rounded-full bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 uppercase">
                {(usage?.voice_plan || "starter_free").replace(/_/g, " ")}
              </span>
            </div>
            {usage && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs font-semibold text-gray-700 dark:text-slate-200">
                  <span>
                    Used: {usage.used_minutes_month} / {usage.total_minutes_limit} mins (Bonus: +{usage.bonus_minutes})
                  </span>
                  <span>{usage.remaining_minutes} mins remaining</span>
                </div>
                <div className="w-full h-2.5 rounded-full bg-gray-100 dark:bg-slate-800 overflow-hidden">
                  <div
                    className={`h-full rounded-full ${
                      usage.quota_exceeded ? "bg-rose-600" : "bg-emerald-600"
                    }`}
                    style={{
                      width: `${Math.min(
                        100,
                        usage.total_minutes_limit > 0
                          ? Math.round((usage.used_minutes_month / usage.total_minutes_limit) * 100)
                          : 0
                      )}%`,
                    }}
                  />
                </div>
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <form
              onSubmit={handleStartVoiceTopup}
              className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3"
            >
              <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                Top Up Voice Minutes (Paystack / Flutterwave)
              </h3>
              <div>
                <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                  Minute Pack
                </label>
                {topupPacks.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-gray-300 dark:border-slate-700 px-3 py-2.5 text-xs text-gray-500 dark:text-slate-400">
                    {loadingSettings
                      ? "Loading live voice minute packs..."
                      : "No top-up packs configured on the server yet."}
                  </div>
                ) : (
                  <select
                    value={selectedPackId}
                    onChange={(e) => setSelectedPackId(e.target.value)}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
                  >
                    {topupPacks.map((pk) => (
                      <option key={pk.id} value={pk.id}>
                        {pk.label} - NGN {pk.amount_ngn.toLocaleString()}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                    Gateway
                  </label>
                  <select
                    value={topupProvider}
                    onChange={(e) => setTopupProvider(e.target.value as "paystack" | "flutterwave")}
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
                  >
                    <option value="paystack">Paystack (NGN/USSD/Transfer)</option>
                    <option value="flutterwave">Flutterwave</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-gray-600 dark:text-slate-300 mb-1">
                    Billing Email
                  </label>
                  <input
                    type="email"
                    value={topupEmail}
                    onChange={(e) => setTopupEmail(e.target.value)}
                    placeholder="owner@business.com"
                    className="w-full bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 rounded-xl px-3 py-2 text-xs text-gray-900 dark:text-white"
                  />
                </div>
              </div>
              <button
                type="submit"
                disabled={startingTopup || topupPacks.length === 0 || !selectedPackId}
                className="w-full py-2 rounded-xl text-xs font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 cursor-pointer"
              >
                {startingTopup ? "Generating Payment Link..." : "Pay & Add Voice Minutes"}
              </button>
            </form>

            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 sm:p-5 space-y-3">
              <h3 className="text-sm font-extrabold text-gray-900 dark:text-white">
                +234 Telephony &amp; WhatsApp Calling Webhooks
              </h3>
              <div className="space-y-2 text-xs text-gray-600 dark:text-slate-300">
                <div>
                  <span className="font-bold text-gray-800 dark:text-white block">
                    Africa&apos;s Talking Nigeria Voice / SIP Callback:
                  </span>
                  <code className="block mt-1 p-2 rounded-lg bg-gray-50 dark:bg-slate-800 text-[11px] break-all">
                    {`${API_BASE}/webhook/africastalking/voice`}
                  </code>
                </div>
                <div>
                  <span className="font-bold text-gray-800 dark:text-white block">
                    WhatsApp Business Calling API (Tier 2 Numbers):
                  </span>
                  <code className="block mt-1 p-2 rounded-lg bg-gray-50 dark:bg-slate-800 text-[11px] break-all">
                    {`${API_BASE}/webhook/whatsapp`}
                  </code>
                </div>
                <p className="text-[11px] text-gray-500 dark:text-slate-400">
                  LiveKit SIP Status:{" "}
                  <strong>{caps?.livekit_sip_configured ? "Connected" : "Add LIVEKIT_SIP_HOST on server"}</strong>
                </p>
              </div>
              {topups.length > 0 && (
                <div className="pt-2 border-t border-gray-100 dark:border-slate-800 space-y-1.5">
                  <div className="text-[11px] font-bold text-gray-700 dark:text-slate-200">Recent Top-Ups</div>
                  {topups.slice(0, 4).map((tp) => (
                    <div key={tp.id} className="flex items-center justify-between text-[11px]">
                      <span>
                        {tp.minutes_purchased} mins ({tp.provider})
                      </span>
                      <span
                        className={`font-bold uppercase ${
                          tp.status === "paid" ? "text-emerald-600" : "text-amber-600"
                        }`}
                      >
                        {tp.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Transcript & Recording Modal */}
      {selectedCallDetail && (
        <div
          className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4"
          onClick={() => setSelectedCallDetail(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 max-w-lg w-full p-5 space-y-3 max-h-[85vh] overflow-y-auto"
          >
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-sm font-extrabold text-gray-900 dark:text-white">
                Call #{selectedCallDetail.id} ({selectedCallDetail.language_detected})
              </h4>
              <button
                type="button"
                onClick={() => setSelectedCallDetail(null)}
                className="text-xs font-bold px-2.5 py-1 rounded-lg bg-gray-100 dark:bg-slate-800 cursor-pointer"
              >
                Close
              </button>
            </div>
            {selectedCallDetail.recording_url && (
              <audio controls src={selectedCallDetail.recording_url} className="w-full" />
            )}
            <div className="text-xs text-gray-700 dark:text-slate-200 bg-gray-50 dark:bg-slate-800 rounded-xl p-3">
              <strong>Summary:</strong> {selectedCallDetail.summary || "No summary recorded."}
              {selectedCallDetail.drop_reason && (
                <div className="mt-1 text-rose-600 dark:text-rose-400">
                  <strong>Drop-Off Reason:</strong> {selectedCallDetail.drop_reason}
                </div>
              )}
            </div>
            <div className="space-y-2">
              {(selectedCallDetail.transcript || []).map((t, idx) => (
                <div key={idx} className="text-xs p-2 rounded-xl border border-gray-200 dark:border-slate-800">
                  <span className="font-bold uppercase text-[10px] mr-1.5">
                    {t.role === "caller" ? "Caller" : "AI"}:
                  </span>
                  {t.text}
                </div>
              ))}
            </div>
            {onOpenChatThread && selectedCallDetail.caller_phone && (
              <button
                type="button"
                onClick={() => {
                  const phone = selectedCallDetail.caller_phone;
                  setSelectedCallDetail(null);
                  onOpenChatThread(phone);
                }}
                className="w-full py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white cursor-pointer"
              >
                Open WhatsApp Thread ({selectedCallDetail.caller_phone})
              </button>
            )}
          </div>
        </div>
      )}
      <ConfirmAlertModal
        dialog={confirmDialog}
        busy={confirmBusy}
        onClose={() => {
          if (!confirmBusy) setConfirmDialog(null);
        }}
        onConfirm={async () => {
          if (!confirmDialog || confirmBusy) return;
          setConfirmBusy(true);
          try {
            await confirmDialog.onConfirm();
          } finally {
            setConfirmBusy(false);
            setConfirmDialog(null);
          }
        }}
      />
      <ExportModal
        open={Boolean(exportDataset)}
        dataset={exportDataset}
        onClose={() => setExportDataset(null)}
        onExported={(format, count) => {
          onToast("success", "Export Downloaded", `Exported ${count} record(s) as ${format.toUpperCase()}.`);
        }}
      />
    </div>
  );
}
