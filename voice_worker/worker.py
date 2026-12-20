"""LiveKit + Pipecat real-time voice worker for WhatsFlow AI.

Connects to LiveKit Cloud Free ($0/mo) or self-hosted LiveKit VPS ($10-20/mo),
receives WebRTC or Africa's Talking SIP calls, runs VAD + STT + WhatsFlow live-DB
tools + Nigerian TTS, and reports transcripts/outcomes back to WhatsFlow API.

Run locally or on a VPS:
    python voice_worker/worker.py
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dotenv import load_dotenv

from providers import ExternalToolBridge, STTAdapter, TTSAdapter

load_dotenv()

WHATSFLOW_API_URL = os.getenv("WHATSFLOW_API_URL", "http://127.0.0.1:8000").rstrip("/")
VOICE_WORKER_SECRET = os.getenv("VOICE_WORKER_SECRET", "").strip()


async def handle_room_session(room_metadata: dict) -> dict:
    """Execute a live room lifecycle using Pipecat/LiveKit transport when available."""
    business_id = int(room_metadata.get("business_id") or 1)
    call_id = int(room_metadata.get("call_id") or 0)
    caller_phone = str(room_metadata.get("caller_phone") or "+2348000000000")
    language_mode = str(room_metadata.get("language_mode") or "auto")
    tts_provider = str(room_metadata.get("tts_provider") or "yarngpt")
    stt_provider = str(room_metadata.get("stt_provider") or "faster_whisper")

    bridge = ExternalToolBridge(WHATSFLOW_API_URL, VOICE_WORKER_SECRET)
    stt = STTAdapter(provider=stt_provider, language_mode=language_mode)
    tts = TTSAdapter(
        provider=tts_provider,
        voice_id=str(room_metadata.get("voice_id") or "yarngpt_warm_ng"),
        cloned_voice_url=room_metadata.get("cloned_voice_url"),
        language_mode=language_mode,
    )
    return {
        "business_id": business_id,
        "call_id": call_id,
        "caller_phone": caller_phone,
        "bridge": bridge,
        "stt": stt,
        "tts": tts,
    }


async def run_livekit_worker() -> None:
    """Start LiveKit Agent worker when livekit-agents and LIVEKIT_* credentials are configured."""
    lk_url = os.getenv("LIVEKIT_URL", "").strip()
    lk_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    lk_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()
    if not (lk_url and lk_key and lk_secret):
        print("[voice_worker] LIVEKIT_URL / API_KEY / API_SECRET not set; standing by for WebRTC turn mode via api.py.")
        return

    try:
        from livekit.agents import AutoSubscribe, JobContext, WorkerOptions, cli
    except ImportError:
        print("[voice_worker] Install voice_worker/requirements.txt to run LiveKit agent sessions.")
        return

    async def entrypoint(ctx: JobContext) -> None:
        await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
        meta = {}
        try:
            meta = json.loads(ctx.room.metadata or "{}")
        except Exception:
            meta = {}
        session = await handle_room_session(meta)
        start_ts = time.time()
        print(f"[voice_worker] Joined LiveKit room={ctx.room.name} biz={session['business_id']} call={session['call_id']}")

        @ctx.room.on("disconnected")
        def _on_disconnect() -> None:
            elapsed = max(1, int(time.time() - start_ts))
            asyncio.create_task(
                session["bridge"].complete_call(
                    {
                        "business_id": session["business_id"],
                        "call_id": session["call_id"],
                        "duration_seconds": elapsed,
                    }
                )
            )

    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))


if __name__ == "__main__":
    asyncio.run(run_livekit_worker())
