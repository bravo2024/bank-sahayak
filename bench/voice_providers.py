"""TTS provider chain with fallback, hosted-first.

Primary (paid/keyed, cached + ledgered by voice_store):
  * ``gnani``       Gnani hosted REST API (Timbre v3 TTS), one key.

Free / keyless hosted fallbacks (no self-hosting, no API key):
  * ``edge``        Microsoft Edge neural read-aloud voices (edge-tts), MP3 -> 16 kHz WAV.
                    Indian voices: en-IN-NeerjaNeural, hi-IN-SwaraNeural, ta-IN-PallaviNeural.
  * ``gtranslate``  Google Translate TTS endpoint (translate.googleapis.com), MP3 -> 16 kHz WAV.

Optional keyed / self-hosted providers:
  * ``gemini_tts``  Gemini TTS preview (gemini-2.5-flash-preview-tts) via GEMINI_API_KEY.
  * ``nvidia_nim``  Self-hosted NVIDIA NIM container (chatterbox / magpie). The hosted
                    integrate.api.nvidia.com catalog exposes no TTS route (probed: 33
                    models, none TTS; /v1/audio/speech and /v1/audio/synthesize -> 404),
                    so this path only works against a container you run yourself.

Providers are tried in chain order. Every successful clip is cached by
(provider, voice/model, language, text) under ``.cache/voice/`` so replays cost nothing.
When ``allow_live=False`` (public demo) keyed providers only serve cache hits; the
keyless providers may still synthesize live unless ``SAHAYAK_FREE_TTS=0``.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

import requests

from bank.audio import pcm_info, repair_wav

from . import voice_store

ROOT = Path(__file__).resolve().parents[1]
NIM_CACHE = ROOT / ".cache" / "voice" / "nim"
FREE_CACHE = ROOT / ".cache" / "voice" / "free"

GNANI_LANG = {"en": "en-IN", "hi": "hi-IN", "hinglish": "hi-en", "ta": "ta-IN",
              "bn": "bn-IN", "mr": "mr-IN", "te": "te-IN"}
RIVA_LANG = {"en": "en-IN", "hi": "hi-IN", "hinglish": "hi-IN", "ta": "ta-IN",
             "bn": "bn-IN", "mr": "mr-IN", "te": "te-IN"}

#: Providers that need no API key and no self-hosting.
KEYLESS_PROVIDERS = ("edge", "gtranslate")

#: Default voices for the Edge neural TTS provider, per Bank Sahayak language.
EDGE_VOICES = {
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-SwaraNeural",
    "hinglish": "hi-IN-SwaraNeural",
    "ta": "ta-IN-PallaviNeural",
    "bn": "bn-IN-TanishaaNeural",
    "mr": "mr-IN-AarohiNeural",
    "te": "te-IN-ShrutiNeural",
}

#: Google Translate TTS language codes.
GT_LANG = {"en": "en", "hi": "hi", "hinglish": "hi", "ta": "ta",
           "bn": "bn", "mr": "mr", "te": "te"}

DEFAULT_CHAIN = ("gnani", "edge", "gtranslate")


class ProviderUnavailable(RuntimeError):
    """This provider cannot serve the request; try the next one."""


class AllProvidersFailed(RuntimeError):
    def __init__(self, attempts: list[dict]):
        self.attempts = attempts
        super().__init__("; ".join(f"{a['provider']}: {a.get('error', '')}" for a in attempts))


def setting(name: str, default: str = "") -> str:
    """Read a setting from the environment, then from Streamlit secrets (cloud)."""
    v = os.environ.get(name)
    if v not in (None, ""):
        return str(v)
    try:
        import streamlit as st  # type: ignore
        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:  # noqa: BLE001
        pass
    return default


def public_mode() -> bool:
    """True when deployed as a public demo (SAHAYAK_PUBLIC_DEMO=1 in env or secrets)."""
    return setting("SAHAYAK_PUBLIC_DEMO", "0").strip().lower() in ("1", "true", "yes")


def live_tts_allowed() -> bool:
    """Keyed/paid providers do not spend the operator's credits on public deployments."""
    if not public_mode():
        return True
    return setting("SAHAYAK_LIVE_TTS", "0").strip().lower() in ("1", "true", "yes")


def free_tts_allowed() -> bool:
    """Keyless providers (Edge, Google Translate) may run live even on public demos."""
    return setting("SAHAYAK_FREE_TTS", "1").strip().lower() not in ("0", "false", "no", "off")


@dataclass
class NvidiaNimConfig:
    base_url: str = ""
    mode: str = "riva"               # "riva" | "openai"
    model: str = "resembleai/chatterbox-multilingual-tts"
    voice: str = ""
    language_code: str = ""
    api_key: str = ""
    timeout_s: float = 30.0

    @classmethod
    def from_env(cls) -> "NvidiaNimConfig":
        return cls(
            base_url=setting("NIM_TTS_URL", "").strip(),
            mode=setting("NIM_TTS_MODE", "riva").strip() or "riva",
            model=setting("NIM_TTS_MODEL", "resembleai/chatterbox-multilingual-tts").strip(),
            voice=setting("NIM_TTS_VOICE", "").strip(),
            language_code=setting("NIM_TTS_LANGUAGE_CODE", "").strip(),
            api_key=setting("NIM_TTS_API_KEY", "").strip(),
            timeout_s=float(setting("NIM_TTS_TIMEOUT_S", "30")),
        )


@dataclass
class TTSResult:
    audio: bytes
    provider: str
    model: str
    language: str
    wall_s: float
    cached: bool
    duration_s: float = 0.0
    attempts: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.audio)


def _sha(*parts) -> str:
    blob = json.dumps(parts, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


# --------------------------------------------------------------------------- #
# Shared WAV helpers
# --------------------------------------------------------------------------- #

def _ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return shutil.which("ffmpeg") or ""


def _mp3_to_wav(mp3: bytes) -> bytes:
    """Decode MP3 bytes to 16 kHz mono 16-bit WAV (same shape as Gnani clips)."""
    if not mp3:
        raise ProviderUnavailable("empty audio response")
    if mp3[:4] == b"RIFF":
        return repair_wav(mp3)
    exe = _ffmpeg_exe()
    if not exe:
        raise ProviderUnavailable("ffmpeg not available (pip install imageio-ffmpeg)")
    try:
        p = subprocess.run(
            [exe, "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
             "-f", "wav", "-ar", "16000", "-ac", "1", "pipe:1"],
            input=mp3, capture_output=True, timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"ffmpeg failed: {type(exc).__name__}: {exc}") from exc
    if p.returncode != 0 or not p.stdout:
        snippet = (p.stderr or b"")[:120].decode("utf-8", "replace").replace("\n", " ")
        raise ProviderUnavailable(f"MP3 decode failed: {snippet}")
    return repair_wav(p.stdout)


def _pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1, width: int = 2) -> bytes:
    """Wrap raw little-endian PCM (e.g. Gemini TTS audio/L16) in a WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _cache_get(cache_dir: Path, key: str, provider: str, model: str,
               language: str) -> TTSResult | None:
    wav_p, js_p = cache_dir / f"{key}.wav", cache_dir / f"{key}.json"
    if wav_p.exists() and js_p.exists():
        try:
            meta = json.loads(js_p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        return TTSResult(wav_p.read_bytes(), provider, model, language,
                         meta.get("wall_s", 0.0), True, meta.get("duration_s", 0.0))


def _cache_put(cache_dir: Path, key: str, audio: bytes, provider: str, model: str,
               voice: str, language: str, text: str, wall: float,
               extra: dict | None = None) -> TTSResult:
    info = pcm_info(audio)
    if not info["ok"] or info["duration_s"] <= 0:
        raise ProviderUnavailable(f"{provider} audio was not decodable WAV")
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{key}.wav").write_bytes(audio)
    meta = {
        "provider": provider, "model": model, "voice": voice, "language": language,
        "duration_s": round(info["duration_s"], 3), "wall_s": wall, "text": text,
    }
    if extra:
        meta.update(extra)
    (cache_dir / f"{key}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return TTSResult(audio, provider, model, language, wall, False,
                     round(info["duration_s"], 3))


def _cache_count(cache_dir: Path) -> int:
    return len(list(cache_dir.glob("*.wav"))) if cache_dir.exists() else 0


def _run_coro(coro):
    """Run a coroutine from sync code, even if an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


# --------------------------------------------------------------------------- #
# Gnani provider (hosted, cached + ledgered by voice_store)
# --------------------------------------------------------------------------- #

def gnani_tts(text: str, language: str) -> TTSResult:
    t0 = time.perf_counter()
    try:
        out = voice_store.tts(text, GNANI_LANG.get(language, language))
    except Exception as exc:  # CacheMiss, BudgetExceeded, CallFailed
        raise ProviderUnavailable(f"gnani: {type(exc).__name__}: {str(exc)[:160]}") from exc
    return TTSResult(
        audio=out.audio, provider="gnani", model=out.meta.get("served_model", "timbre-v3.0"),
        language=language, wall_s=out.meta.get("wall_s", round(time.perf_counter() - t0, 3)),
        cached=out.cached, duration_s=out.duration_s,
    )


# --------------------------------------------------------------------------- #
# Edge neural TTS provider (free, keyless, hosted by Microsoft's read-aloud)
# --------------------------------------------------------------------------- #

def _edge_mp3(text: str, voice: str, rate: str) -> bytes:
    """Collect MP3 bytes from edge-tts. Imported lazily so the package is optional."""
    try:
        import edge_tts as _edge  # type: ignore
    except ImportError as exc:
        raise ProviderUnavailable("edge-tts not installed (pip install edge-tts)") from exc

    async def collect() -> bytes:
        buf = bytearray()
        async for chunk in _edge.Communicate(text, voice=voice, rate=rate).stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)

    return _run_coro(collect())


def edge_tts(text: str, language: str, *, voice: str = "", rate: str = "",
             allow_live: bool = True) -> TTSResult:
    lang = language if language in EDGE_VOICES else "en"
    voice = voice or setting(f"EDGE_TTS_VOICE_{lang.upper()}", "") or EDGE_VOICES[lang]
    rate = rate or setting("EDGE_TTS_RATE", "+0%")
    model = "edge-neural"
    key = _sha("edge", voice, rate, language, text)
    hit = _cache_get(FREE_CACHE, key, "edge", model, language)
    if hit:
        return hit
    if not allow_live:
        raise ProviderUnavailable("edge: live calls disabled (cache miss)")
    t0 = time.perf_counter()
    try:
        mp3 = _edge_mp3(text, voice, rate)
    except ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"edge request failed: {type(exc).__name__}: {str(exc)[:140]}") from exc
    if not mp3:
        raise ProviderUnavailable("edge returned no audio")
    try:
        audio = _mp3_to_wav(mp3)
    except ProviderUnavailable as exc:
        raise ProviderUnavailable(f"edge: {exc}") from exc
    wall = round(time.perf_counter() - t0, 3)
    return _cache_put(FREE_CACHE, key, audio, "edge", model, voice, language, text, wall,
                      {"engine": "edge-tts"})


# --------------------------------------------------------------------------- #
# Google Translate TTS provider (free, keyless, hosted)
# --------------------------------------------------------------------------- #

def _split_for_tts(text: str, limit: int = 180) -> list[str]:
    """Google Translate TTS rejects long text; split on sentence/word boundaries."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = max(rest.rfind(". ", 0, limit), rest.rfind("? ", 0, limit),
                  rest.rfind("! ", 0, limit), rest.rfind("। ", 0, limit),
                  rest.rfind(" ", 0, limit))
        if cut <= 0:
            cut = limit
        parts.append(rest[:cut + 1].strip())
        rest = rest[cut + 1:].strip()
    if rest:
        parts.append(rest)
    return [p for p in parts if p]


def _gt_mp3(text: str, tl: str) -> bytes:
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_tts",
            params={"ie": "UTF-8", "client": "gtx", "tl": tl, "q": text},
            headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
        )
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"gtranslate request failed: {type(exc).__name__}: {exc}") from exc
    if r.status_code != 200:
        raise ProviderUnavailable(f"gtranslate HTTP {r.status_code}: {r.text[:120]}")
    body = r.content or b""
    if len(body) < 200 or body[:1] in (b"<", b"{"):
        raise ProviderUnavailable("gtranslate returned no audio")
    return body


def gtranslate_tts(text: str, language: str, *, allow_live: bool = True) -> TTSResult:
    tl = GT_LANG.get(language, "en")
    model = "google-translate-tts"
    key = _sha("gtranslate", tl, language, text)
    hit = _cache_get(FREE_CACHE, key, "gtranslate", model, language)
    if hit:
        return hit
    if not allow_live:
        raise ProviderUnavailable("gtranslate: live calls disabled (cache miss)")
    chunks = _split_for_tts(text)
    if not chunks:
        raise ProviderUnavailable("gtranslate: empty text")
    t0 = time.perf_counter()
    mp3 = b"".join(_gt_mp3(chunk, tl) for chunk in chunks)
    try:
        audio = _mp3_to_wav(mp3)
    except ProviderUnavailable as exc:
        raise ProviderUnavailable(f"gtranslate: {exc}") from exc
    wall = round(time.perf_counter() - t0, 3)
    return _cache_put(FREE_CACHE, key, audio, "gtranslate", model, tl, language, text, wall,
                      {"engine": "translate.googleapis.com", "chunks": len(chunks)})


# --------------------------------------------------------------------------- #
# Gemini TTS provider (optional keyed API, free tier on the existing key)
# --------------------------------------------------------------------------- #

def _gemini_key() -> str:
    k = setting("GEMINI_API_KEY", "")
    if k:
        return k
    try:
        import bank.llm  # noqa: F401  (loads sibling .env keys into os.environ, never printed)
    except Exception:  # noqa: BLE001
        pass
    return os.environ.get("GEMINI_API_KEY", "").strip()


def _gemini_pcm_rate(mime: str) -> int:
    m = re.search(r"rate=(\d+)", mime or "")
    return int(m.group(1)) if m else 24000


def gemini_tts(text: str, language: str, *, model: str = "", voice: str = "",
               post=None, allow_live: bool = True) -> TTSResult:
    model = model or setting("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    voice = voice or setting("GEMINI_TTS_VOICE", "Kore")
    key = _sha("gemini", model, voice, language, text)
    hit = _cache_get(FREE_CACHE, key, "gemini_tts", model, language)
    if hit:
        return hit
    if not allow_live:
        raise ProviderUnavailable("gemini_tts: live calls disabled (cache miss)")
    api_key = _gemini_key()
    if not api_key:
        raise ProviderUnavailable("gemini_tts: GEMINI_API_KEY not set")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    t0 = time.perf_counter()
    post = post or requests.post
    try:
        resp = post(url, params={"key": api_key}, json=body, timeout=45)
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"gemini_tts request failed: {type(exc).__name__}: {exc}") from exc
    status = getattr(resp, "status_code", 0)
    if status != 200:
        snippet = (getattr(resp, "text", "") or "")[:120].replace("\n", " ")
        raise ProviderUnavailable(f"gemini_tts HTTP {status}: {snippet}")
    try:
        parts = resp.json()["candidates"][0]["content"]["parts"]
        inline = parts[0]["inlineData"]
        pcm = base64.b64decode(inline["data"])
        mime = inline.get("mimeType", "")
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"gemini_tts returned no audio payload: {exc}") from exc
    if not pcm:
        raise ProviderUnavailable("gemini_tts returned empty audio")
    audio = _pcm_to_wav(pcm, rate=_gemini_pcm_rate(mime))
    wall = round(time.perf_counter() - t0, 3)
    return _cache_put(FREE_CACHE, key, audio, "gemini_tts", model, voice, language, text, wall,
                      {"mime": mime})


# --------------------------------------------------------------------------- #
# Speech-to-text: Gnani Prisma (primary) -> Gemini (free-tier key) fallback
# --------------------------------------------------------------------------- #

@dataclass
class STTResult:
    text: str
    provider: str
    model: str
    language_code: str
    wall_s: float
    cached: bool
    attempts: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.text)


def _gemini_stt_model() -> str:
    return setting("GEMINI_STT_MODEL", "gemini-2.5-flash")


def gemini_stt(audio: bytes, language_code: str = "indic-auto", *, model: str = "",
               post=None, allow_live: bool = True) -> STTResult:
    """Transcribe a WAV clip with Gemini (used only when Gnani Prisma is unavailable)."""
    model = model or _gemini_stt_model()
    audio_sha = hashlib.sha256(audio).hexdigest()
    key = _sha("gemini_stt", model, language_code, audio_sha)
    FREE_CACHE.mkdir(parents=True, exist_ok=True)
    js_p = FREE_CACHE / f"stt_{key}.json"
    if js_p.exists():
        try:
            meta = json.loads(js_p.read_text(encoding="utf-8"))
            return STTResult(meta.get("text", ""), "gemini_stt", model, language_code,
                             meta.get("wall_s", 0.0), True)
        except json.JSONDecodeError:
            pass
    if not allow_live:
        raise ProviderUnavailable("gemini_stt: live calls disabled (cache miss)")
    api_key = _gemini_key()
    if not api_key:
        raise ProviderUnavailable("gemini_stt: GEMINI_API_KEY not set")
    prompt = ("Transcribe the speech in this audio verbatim in the language and script it was "
              "spoken in. Return only the transcript text, with no quotes, labels or explanation.")
    body = {"contents": [{"parts": [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(audio).decode("ascii")}},
        {"text": prompt},
    ]}]}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    t0 = time.perf_counter()
    post = post or requests.post
    try:
        resp = post(url, params={"key": api_key}, json=body, timeout=45)
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"gemini_stt request failed: {type(exc).__name__}: {exc}") from exc
    status = getattr(resp, "status_code", 0)
    if status != 200:
        snippet = (getattr(resp, "text", "") or "")[:120].replace("\n", " ")
        raise ProviderUnavailable(f"gemini_stt HTTP {status}: {snippet}")
    try:
        parts = resp.json()["candidates"][0]["content"]["parts"]
        text = "".join(str(p.get("text", "")) for p in parts).strip()
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"gemini_stt returned no transcript: {exc}") from exc
    if not text:
        raise ProviderUnavailable("gemini_stt returned empty transcript")
    wall = round(time.perf_counter() - t0, 3)
    js_p.write_text(json.dumps({
        "text": text, "model": model, "language_code": language_code, "wall_s": wall,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return STTResult(text, "gemini_stt", model, language_code, wall, False)


def _gnani_stt(audio: bytes, language_code: str) -> STTResult:
    try:
        out = voice_store.stt(audio, language_code=language_code)
    except Exception as exc:  # CacheMiss, BudgetExceeded, CallFailed
        raise ProviderUnavailable(f"gnani_stt: {type(exc).__name__}: {str(exc)[:160]}") from exc
    return STTResult(out.text or "", "gnani", "prisma-v3.0", language_code,
                     out.wall_s, out.cached)


def transcribe(audio: bytes, language_code: str = "indic-auto", *, allow_live: bool = True,
               gnani_fn=None, gemini_fn=None) -> STTResult:
    """STT chain: Gnani Prisma first (cached + ledgered), then Gemini as a fallback."""
    gnani_fn = gnani_fn or _gnani_stt
    gemini_fn = gemini_fn or gemini_stt
    attempts: list[dict] = []
    for name in ("gnani", "gemini_stt"):
        t0 = time.perf_counter()
        try:
            if name == "gnani":
                if not allow_live:
                    prev = voice_store.is_offline()
                    voice_store.set_offline(True)
                    try:
                        out = gnani_fn(audio, language_code)
                    finally:
                        voice_store.set_offline(prev)
                else:
                    out = gnani_fn(audio, language_code)
            else:
                out = gemini_fn(audio, language_code, allow_live=allow_live)
            attempts.append({"provider": name, "ok": True, "error": "",
                             "wall_s": round(time.perf_counter() - t0, 3),
                             "cached": out.cached})
            out.attempts = attempts
            return out
        except Exception as exc:  # noqa: BLE001
            attempts.append({"provider": name, "ok": False,
                             "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                             "wall_s": round(time.perf_counter() - t0, 3), "cached": False})
    raise AllProvidersFailed(attempts)


# --------------------------------------------------------------------------- #
# NVIDIA NIM provider (self-hosted endpoint)
# --------------------------------------------------------------------------- #

def _nim_body(text: str, language: str, cfg: NvidiaNimConfig) -> tuple[str, dict]:
    base = cfg.base_url.rstrip("/")
    code = cfg.language_code or RIVA_LANG.get(language, "hi-IN")
    if cfg.mode == "openai":
        url = base + "/v1/audio/speech"
        body = {
            "model": cfg.model,
            "input": text,
            "voice": cfg.voice or "alloy",
            "response_format": "wav",
        }
        return url, body
    url = base + "/v1/audio/synthesize"
    body = {
        "text": text,
        "language_code": code,
        "encoding": "LINEAR_PCM",
        "sample_rate_hz": 16000,
    }
    if cfg.voice:
        body["voice_name"] = cfg.voice
    return url, body


def _extract_audio(resp) -> bytes:
    content = resp.content or b""
    if content[:4] == b"RIFF":
        return content
    ctype = (resp.headers.get("content-type") or "").lower() if hasattr(resp, "headers") else ""
    if "json" in ctype or content[:1] in (b"{", b"["):
        try:
            obj = resp.json()
        except Exception:  # noqa: BLE001
            obj = None
        if isinstance(obj, dict):
            for key in ("audio", "audio_b64", "wav"):
                val = obj.get(key)
                if isinstance(val, str) and val:
                    try:
                        return base64.b64decode(val)
                    except Exception:  # noqa: BLE001
                        pass
        raise ProviderUnavailable("NIM returned JSON without base64 audio")
    raise ProviderUnavailable("NIM returned no WAV audio")


def nim_tts(text: str, language: str, cfg: NvidiaNimConfig, post=None,
            allow_live: bool = True) -> TTSResult:
    key = _sha("nim", cfg.mode, cfg.base_url, cfg.model, cfg.voice, cfg.language_code, language, text)
    hit = _cache_get(NIM_CACHE, key, "nvidia_nim", cfg.model, language)
    if hit:
        return hit
    if not allow_live:
        raise ProviderUnavailable("nvidia_nim: live calls disabled (cache miss)")
    if not (cfg.base_url or "").strip():
        raise ProviderUnavailable("NIM TTS base URL not set (self-hosted NIM container required)")
    post = post or requests.post
    url, body = _nim_body(text, language, cfg)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = "Bearer " + cfg.api_key
    t0 = time.perf_counter()
    try:
        resp = post(url, json=body, headers=headers, timeout=cfg.timeout_s)
    except Exception as exc:  # noqa: BLE001
        raise ProviderUnavailable(f"NIM request failed: {type(exc).__name__}: {exc}") from exc
    status = getattr(resp, "status_code", 0)
    if status != 200:
        snippet = (getattr(resp, "text", "") or "")[:120].replace("\n", " ")
        raise ProviderUnavailable(f"NIM HTTP {status}: {snippet}")
    audio = repair_wav(_extract_audio(resp))
    info = pcm_info(audio)
    if not info["ok"] or info["duration_s"] <= 0:
        raise ProviderUnavailable("NIM audio was not decodable WAV")
    wall = round(time.perf_counter() - t0, 3)
    return _cache_put(NIM_CACHE, key, audio, "nvidia_nim", cfg.model, cfg.voice, language, text, wall,
                      {"mode": cfg.mode, "url": url})


# --------------------------------------------------------------------------- #
# Chain
# --------------------------------------------------------------------------- #

def synthesize(text: str, language: str = "en", chain=DEFAULT_CHAIN,
               nim_cfg: NvidiaNimConfig | None = None, nim_post=None, gnani_fn=None,
               edge_fn=None, gt_fn=None, gemini_fn=None, allow_live: bool = True) -> TTSResult:
    """Try providers in `chain` order; return the first success with an attempt log.

    ``allow_live=False`` restricts keyed providers (gnani, nvidia_nim, gemini_tts) to
    cached clips only; keyless providers (edge, gtranslate) stay live unless
    ``SAHAYAK_FREE_TTS=0`` is set.
    """
    nim_cfg = nim_cfg or NvidiaNimConfig.from_env()
    gnani_fn = gnani_fn or gnani_tts
    edge_fn = edge_fn or edge_tts
    gt_fn = gt_fn or gtranslate_tts
    gemini_fn = gemini_fn or gemini_tts
    attempts: list[dict] = []
    for name in chain:
        t0 = time.perf_counter()
        live = free_tts_allowed() if name in KEYLESS_PROVIDERS else allow_live
        try:
            if name == "gnani":
                if not live:
                    prev = voice_store.is_offline()
                    voice_store.set_offline(True)
                    try:
                        res = gnani_fn(text, language)
                    finally:
                        voice_store.set_offline(prev)
                else:
                    res = gnani_fn(text, language)
            elif name == "edge":
                res = edge_fn(text, language, allow_live=live)
            elif name == "gtranslate":
                res = gt_fn(text, language, allow_live=live)
            elif name == "gemini_tts":
                res = gemini_fn(text, language, allow_live=live)
            elif name == "nvidia_nim":
                res = nim_tts(text, language, nim_cfg, post=nim_post, allow_live=live)
            else:
                raise ProviderUnavailable(f"unknown provider {name!r}")
            attempts.append({"provider": name, "ok": True, "error": "",
                             "wall_s": round(time.perf_counter() - t0, 3),
                             "cached": res.cached})
            res.attempts = attempts
            return res
        except Exception as exc:  # noqa: BLE001
            attempts.append({"provider": name, "ok": False,
                             "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                             "wall_s": round(time.perf_counter() - t0, 3), "cached": False})
    raise AllProvidersFailed(attempts)


def chain_status(nim_cfg: NvidiaNimConfig | None = None) -> dict:
    nim_cfg = nim_cfg or NvidiaNimConfig.from_env()
    led = voice_store.ledger()
    return {
        "gnani": {
            "configured": bool(voice_store._key()),
            "spent_est": led["total"]["est_credits"],
            "working_stop_est": led["working_stop_est"],
            "remaining_est": round(led["working_stop_est"] - led["total"]["est_credits"], 2),
            "cache_hits": led["total"]["cache_hits"],
        },
        "edge": {
            "configured": importlib.util.find_spec("edge_tts") is not None and bool(_ffmpeg_exe()),
            "keyless": True,
            "voices": dict(EDGE_VOICES),
            "cached_clips": _cache_count(FREE_CACHE),
        },
        "gtranslate": {
            "configured": bool(_ffmpeg_exe()),
            "keyless": True,
            "endpoint": "translate.googleapis.com/translate_tts",
            "cached_clips": _cache_count(FREE_CACHE),
        },
        "gemini_tts": {
            "configured": bool(_gemini_key()),
            "model": setting("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts"),
            "voice": setting("GEMINI_TTS_VOICE", "Kore"),
            "cached_clips": _cache_count(FREE_CACHE),
        },
        "gemini_stt": {
            "configured": bool(_gemini_key()),
            "model": _gemini_stt_model(),
            "cached_clips": len(list(FREE_CACHE.glob("stt_*.json"))) if FREE_CACHE.exists() else 0,
        },
        "nvidia_nim": {
            "configured": bool((nim_cfg.base_url or "").strip()),
            "base_url": nim_cfg.base_url,
            "mode": nim_cfg.mode,
            "model": nim_cfg.model,
            "voice": nim_cfg.voice,
            "cached_clips": _cache_count(NIM_CACHE),
        },
    }
