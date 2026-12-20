"""Modular STT, TTS, and external integration adapters for the WhatsFlow Voice Worker.

All providers share small uniform interfaces so moving from free tiers
(Modal Starter GPU credits, Faster-Whisper, YarnGPT, Chatterbox MIT) to paid tiers
(Modal always-warm L4, Deepgram, ElevenLabs/Cartesia) requires only config swaps.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any
import httpx


@dataclass
class VoiceTurnResult:
    reply: str
    detected_language: str = "English"
    tts_audio_b64: str | None = None
    tts_mime: str | None = None


class STTAdapter:
    """Speech-to-text router supporting Modal Nigerian models, Gemini audio, or Deepgram."""

    def __init__(self, provider: str = "faster_whisper", language_mode: str = "auto") -> None:
        self.provider = provider
        self.language_mode = language_mode
        self.modal_url = os.getenv("MODAL_VOICE_URL", "").strip().rstrip("/")
        self.deepgram_key = os.getenv("DEEPGRAM_API_KEY", "").strip()

    async def transcribe(self, audio_bytes: bytes, mime_type: str = "audio/wav") -> str:
        if not audio_bytes:
            return ""
        if self.provider in ("faster_whisper", "mms_naija") and self.modal_url:
            async with httpx.AsyncClient(timeout=25) as client:
                res = await client.post(
                    f"{self.modal_url}/stt",
                    json={
                        "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
                        "mime_type": mime_type,
                        "provider": self.provider,
                        "language_mode": self.language_mode,
                    },
                )
                if res.status_code == 200:
                    return (res.json().get("text") or "").strip()

        if self.provider == "deepgram" and self.deepgram_key:
            async with httpx.AsyncClient(timeout=20) as client:
                res = await client.post(
                    "https://api.deepgram.com/v1/listen?model=nova-2&smart_format=true",
                    headers={"Authorization": f"Token {self.deepgram_key}", "Content-Type": mime_type},
                    content=audio_bytes,
                )
                if res.status_code == 200:
                    alts = (
                        res.json()
                        .get("results", {})
                        .get("channels", [{}])[0]
                        .get("alternatives", [{}])
                    )
                    if alts:
                        return (alts[0].get("transcript") or "").strip()

        return ""


class TTSAdapter:
    """Text-to-speech router supporting YarnGPT (Nigerian langs), Chatterbox (MIT cloning), and ElevenLabs."""

    def __init__(
        self,
        provider: str = "yarngpt",
        voice_id: str = "yarngpt_warm_ng",
        cloned_voice_url: str | None = None,
        language_mode: str = "auto",
    ) -> None:
        self.provider = provider
        self.voice_id = voice_id
        self.cloned_voice_url = cloned_voice_url
        self.language_mode = language_mode
        self.modal_url = os.getenv("MODAL_VOICE_URL", "").strip().rstrip("/")
        self.elevenlabs_key = os.getenv("ELEVENLABS_API_KEY", "").strip()

    async def synthesize(self, text: str) -> tuple[bytes | None, str]:
        if not text:
            return None, "audio/wav"

        if self.provider in ("yarngpt", "chatterbox") and self.modal_url:
            async with httpx.AsyncClient(timeout=30) as client:
                res = await client.post(
                    f"{self.modal_url}/tts",
                    json={
                        "text": text,
                        "provider": self.provider,
                        "voice_id": self.voice_id,
                        "cloned_voice_url": self.cloned_voice_url,
                        "language_mode": self.language_mode,
                    },
                )
                if res.status_code == 200:
                    data = res.json()
                    b64 = data.get("audio_base64")
                    if b64:
                        return base64.b64decode(b64), data.get("mime_type", "audio/wav")

        if self.provider == "elevenlabs" and self.elevenlabs_key:
            vid = self.voice_id or "21m00Tcm4TlvDq8ikWAM"
            async with httpx.AsyncClient(timeout=20) as client:
                res = await client.post(
                    f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                    headers={"xi-api-key": self.elevenlabs_key, "Content-Type": "application/json"},
                    json={"text": text, "model_id": "eleven_multilingual_v2"},
                )
                if res.status_code == 200:
                    return res.content, "audio/mpeg"

        return None, "audio/wav"


class ExternalToolBridge:
    """Forwards live voice tool calls to WhatsFlow backend, Google Calendar, webhooks, and MCP servers."""

    def __init__(self, whatsflow_base_url: str, worker_secret: str = "") -> None:
        self.base_url = whatsflow_base_url.rstrip("/")
        self.headers = {"X-Voice-Worker-Key": worker_secret} if worker_secret else {}

    async def process_turn(self, business_id: int, call_id: int, caller_phone: str, text: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.post(
                f"{self.base_url}/api/v1/voice/worker/turn",
                headers=self.headers,
                data={
                    "business_id": str(business_id),
                    "call_id": str(call_id),
                    "caller_phone": caller_phone,
                    "text": text,
                },
            )
            res.raise_for_status()
            return res.json()

    async def complete_call(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(
                f"{self.base_url}/api/v1/voice/worker/call-complete",
                headers=self.headers,
                json=payload,
            )
            res.raise_for_status()
            return res.json()

    async def call_mcp_tool(self, mcp_servers_json: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool request to any configured HTTP/SSE MCP tool bridge URL."""
        try:
            servers = json.loads(mcp_servers_json or "[]")
        except Exception:
            servers = []
        for srv in servers if isinstance(servers, list) else []:
            url = str(srv.get("url") or "").strip().rstrip("/") if isinstance(srv, dict) else ""
            if not url.startswith("http"):
                continue
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    res = await client.post(f"{url}/tools/{tool_name}", json=arguments)
                    if res.status_code == 200:
                        return res.json()
            except Exception:
                continue
        return {"ok": False, "error": "No matching MCP server responded."}
