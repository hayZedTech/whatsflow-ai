"""Serverless GPU worker on Modal for Nigerian ASR/TTS & MIT Voice Cloning.

Deploy with:
    modal deploy voice_worker/modal_gpu.py

Runs on Modal's Starter plan ($0/mo base + $30/mo free compute credits) using an
NVIDIA T4 GPU that scales to zero when idle. Upgrade to an always-warm L4 GPU by
changing `gpu="L4"` and setting `min_containers=1` when traffic grows.
"""

from __future__ import annotations

import base64
import io
import os
import tempfile

try:
    import modal
except ImportError:  # Allows importing/testing locally without modal installed
    modal = None


if modal is not None:
    app = modal.App("whatsflow-nigerian-voice-gpu")
    voice_image = (
        modal.Image.debian_slim(python_version="3.11")
        .apt_install("ffmpeg", "libsndfile1", "git")
        .pip_install(
            "fastapi[standard]>=0.115.0",
            "torch>=2.4.0",
            "torchaudio>=2.4.0",
            "faster-whisper>=1.1.0",
            "transformers>=4.46.0",
            "chatterbox-tts>=0.1.0",
            "httpx>=0.27.0",
            "soundfile>=0.12.1",
        )
    )

    @app.cls(
        image=voice_image,
        gpu=os.getenv("MODAL_GPU_TYPE", "T4"),
        scaledown_window=120,
        min_containers=int(os.getenv("MODAL_MIN_CONTAINERS", "0")),
    )
    class NigerianVoiceEngine:
        @modal.enter()
        def load_models(self) -> None:
            from faster_whisper import WhisperModel
            self.whisper = WhisperModel("small", device="cuda", compute_type="float16")
            self.chatterbox = None
            try:
                from chatterbox.tts import ChatterboxTTS
                self.chatterbox = ChatterboxTTS.from_pretrained(device="cuda")
            except Exception:
                self.chatterbox = None

        @modal.fastapi_endpoint(method="POST")
        def stt(self, payload: dict) -> dict:
            raw = base64.b64decode(payload.get("audio_base64") or "")
            if not raw:
                return {"text": ""}
            with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
                tmp.write(raw)
                tmp.flush()
                segments, info = self.whisper.transcribe(tmp.name, beam_size=3)
                text = " ".join(seg.text.strip() for seg in segments).strip()
                return {"text": text, "language": getattr(info, "language", "en")}

        @modal.fastapi_endpoint(method="POST")
        def tts(self, payload: dict) -> dict:
            import httpx
            import soundfile as sf

            text = (payload.get("text") or "").strip()
            cloned_url = (payload.get("cloned_voice_url") or "").strip()
            if not text or self.chatterbox is None:
                return {"audio_base64": None, "mime_type": "audio/wav"}

            prompt_path = None
            try:
                if cloned_url.startswith("http"):
                    r = httpx.get(cloned_url, timeout=15)
                    if r.status_code == 200:
                        tf = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
                        tf.write(r.content)
                        tf.close()
                        prompt_path = tf.name

                wav = (
                    self.chatterbox.generate(text, audio_prompt_path=prompt_path)
                    if prompt_path
                    else self.chatterbox.generate(text)
                )
                buf = io.BytesIO()
                sf.write(buf, wav.squeeze().cpu().numpy(), self.chatterbox.sr, format="WAV")
                return {
                    "audio_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
                    "mime_type": "audio/wav",
                }
            finally:
                if prompt_path and os.path.exists(prompt_path):
                    os.remove(prompt_path)
