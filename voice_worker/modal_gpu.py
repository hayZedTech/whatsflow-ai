"""Serverless GPU worker on Modal for Nigerian ASR/TTS & MIT Voice Cloning.

Deploy with:
    modal deploy voice_worker/modal_gpu.py

Exposes a single FastAPI ASGI base URL (`MODAL_VOICE_URL`) with `/health`, `/stt`, and `/tts`.
Runs on Modal's Starter plan ($0/mo base + $30/mo free compute credits) using an
NVIDIA T4 GPU that scales to zero when idle. Supports:
- YarnGPT (`saheedniyi/YarnGPT-local`) for Yoruba, Igbo, Hausa, Pidgin & Nigerian English
- Chatterbox (`ChatterboxTTS`, MIT) for 5-10s zero-shot voice cloning
- Faster-Whisper for accurate Nigerian & code-switched speech recognition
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
        .apt_install("ffmpeg", "libsndfile1", "git", "wget")
        .run_commands("git clone https://github.com/saheedniyi02/yarngpt.git /opt/yarngpt")
        .pip_install(
            "fastapi[standard]>=0.115.0",
            "torch>=2.4.0",
            "torchaudio>=2.4.0",
            "faster-whisper>=1.1.0",
            "transformers>=4.46.0",
            "chatterbox-tts>=0.1.0",
            "outetts==0.2.3",
            "uroman",
            "inflect",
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
            import sys
            from faster_whisper import WhisperModel

            self.whisper = WhisperModel("small", device="cuda", compute_type="float16")
            self.chatterbox = None
            self.yarngpt_model = None
            self.yarngpt_tokenizer = None

            try:
                from chatterbox.tts import ChatterboxTTS
                self.chatterbox = ChatterboxTTS.from_pretrained(device="cuda")
            except Exception:
                self.chatterbox = None

            try:
                sys.path.insert(0, "/opt")
                import torch
                import urllib.request
                from transformers import AutoModelForCausalLM
                from yarngpt.audiotokenizer import AudioTokenizerForLocal

                cfg_path = "/tmp/wavtokenizer_config.yaml"
                ckpt_path = "/tmp/wavtokenizer_24k.ckpt"
                if not os.path.exists(cfg_path):
                    urllib.request.urlretrieve(
                        "https://huggingface.co/novateur/WavTokenizer-medium-speech-75token/resolve/main/wavtokenizer_mediumdata_frame75_3s_nq1_code4096_dim512_kmeans200_attn.yaml",
                        cfg_path,
                    )
                if not os.path.exists(ckpt_path):
                    urllib.request.urlretrieve(
                        "https://huggingface.co/novateur/WavTokenizer-medium-speech-75token/resolve/main/wavtokenizer_large_speech_320_24k.ckpt",
                        ckpt_path,
                    )
                hf_path = "saheedniyi/YarnGPT-local"
                self.yarngpt_tokenizer = AudioTokenizerForLocal(hf_path, ckpt_path, cfg_path)
                self.yarngpt_model = AutoModelForCausalLM.from_pretrained(
                    hf_path, torch_dtype=torch.float16
                ).to(self.yarngpt_tokenizer.device)
            except Exception:
                self.yarngpt_model = None
                self.yarngpt_tokenizer = None

        @modal.asgi_app()
        def serve(self):
            from fastapi import FastAPI
            import httpx
            import soundfile as sf

            web_app = FastAPI(title="WhatsFlow Nigerian Voice GPU")

            @web_app.get("/health")
            def health() -> dict:
                return {
                    "ok": True,
                    "whisper_loaded": self.whisper is not None,
                    "yarngpt_loaded": self.yarngpt_model is not None,
                    "chatterbox_loaded": self.chatterbox is not None,
                }

            @web_app.post("/stt")
            def stt(payload: dict) -> dict:
                raw = base64.b64decode(payload.get("audio_base64") or "")
                if not raw:
                    return {"text": ""}
                with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
                    tmp.write(raw)
                    tmp.flush()
                    segments, info = self.whisper.transcribe(tmp.name, beam_size=3)
                    text = " ".join(seg.text.strip() for seg in segments).strip()
                    return {"text": text, "language": getattr(info, "language", "en")}

            @web_app.post("/tts")
            def tts(payload: dict) -> dict:
                text = (payload.get("text") or "").strip()
                provider = (payload.get("provider") or "yarngpt").strip().lower()
                language_mode = (payload.get("language_mode") or "auto").strip().lower()
                cloned_url = (payload.get("cloned_voice_url") or "").strip()
                if not text:
                    return {"audio_base64": None, "mime_type": "audio/wav"}

                lang_map = {
                    "yo": ("yoruba", "yoruba_female1"),
                    "ig": ("igbo", "igbo_female1"),
                    "ha": ("hausa", "hausa_female1"),
                }
                yarn_lang, yarn_speaker = lang_map.get(language_mode, ("english", "idera"))

                if (
                    provider == "yarngpt"
                    and not cloned_url
                    and self.yarngpt_model is not None
                    and self.yarngpt_tokenizer is not None
                ):
                    try:
                        prompt = self.yarngpt_tokenizer.create_prompt(text, yarn_lang, yarn_speaker)
                        input_ids = self.yarngpt_tokenizer.tokenize_prompt(prompt)
                        output = self.yarngpt_model.generate(
                            input_ids=input_ids,
                            temperature=0.1,
                            repetition_penalty=1.1,
                            max_length=4000,
                        )
                        codes = self.yarngpt_tokenizer.get_codes(output)
                        audio = self.yarngpt_tokenizer.get_audio(codes)
                        buf = io.BytesIO()
                        sf.write(buf, audio.squeeze().cpu().numpy(), 24000, format="WAV")
                        return {
                            "audio_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
                            "mime_type": "audio/wav",
                        }
                    except Exception:
                        pass

                if self.chatterbox is None:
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

            return web_app
