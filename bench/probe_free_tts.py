"""Probe free / keyless hosted TTS APIs (NVIDIA hosted has no TTS route).

Candidates probed, no secrets printed or written:
  * edge_tts       Microsoft Edge read-aloud neural voices (free, no key, hosted)
  * gtranslate     Google Translate TTS endpoint (free, no key, hosted)
  * gemini_tts     Gemini TTS preview via the existing GEMINI_API_KEY (if present)
  * pollinations   Pollinations openai-audio (free, no key)

Usage:  python -m bench.probe_free_tts
Writes: artifacts/free_tts_probe.json
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

SAMPLES = {
    "en": "Namaste! You have reached Bank Sahayak. How can I help?",
    "hi": "नमस्ते! आप बैंक सहायक से बात कर रहे हैं।",
    "ta": "வணக்கம்! நீங்கள் பேங்க் சஹாயக் உடன் பேசுகிறீர்கள்.",
}


def _mp3_seconds(mp3: bytes) -> float:
    """Decode an MP3 clip to 16 kHz WAV via ffmpeg and return its duration."""
    try:
        import imageio_ffmpeg
        from bank.audio import repair_wav
        p = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
             "-i", "pipe:0", "-f", "wav", "-ar", "16000", "-ac", "1", "pipe:1"],
            input=mp3, capture_output=True, timeout=30,
        )
        w = wave.open(io.BytesIO(repair_wav(p.stdout)))
        return round(w.getnframes() / w.getframerate(), 2)
    except Exception:  # noqa: BLE001
        return 0.0


def probe_edge() -> dict:
    import edge_tts
    voices = asyncio.run(edge_tts.list_voices())
    indian = sorted(v["ShortName"] for v in voices
                    if v["Locale"].startswith(("en-IN", "hi-IN", "ta-IN")))
    picks = {"en": "en-IN-NeerjaNeural", "hi": "hi-IN-SwaraNeural", "ta": "ta-IN-PallaviNeural"}
    out: dict = {"provider": "edge_tts", "keyless": True, "indian_voices": indian, "samples": {}}

    async def synth(text: str, voice: str) -> bytes:
        buf = b""
        async for chunk in edge_tts.Communicate(text, voice).stream():
            if chunk["type"] == "audio":
                buf += chunk["data"]
        return buf

    for lang, voice in picks.items():
        t0 = time.perf_counter()
        try:
            mp3 = asyncio.run(synth(SAMPLES[lang], voice))
            out["samples"][lang] = {
                "voice": voice, "ok": len(mp3) > 1000, "bytes": len(mp3),
                "duration_s": _mp3_seconds(mp3), "wall_s": round(time.perf_counter() - t0, 2),
            }
        except Exception as exc:  # noqa: BLE001
            out["samples"][lang] = {"voice": voice, "ok": False,
                                    "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return out


def probe_gtranslate() -> dict:
    tl = {"en": "en", "hi": "hi", "ta": "ta"}
    out: dict = {"provider": "gtranslate", "keyless": True, "samples": {}}
    for lang, code in tl.items():
        t0 = time.perf_counter()
        try:
            r = requests.get(
                "https://translate.googleapis.com/translate_tts",
                params={"ie": "UTF-8", "client": "gtx", "tl": code, "q": SAMPLES[lang]},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
            )
            ok = r.status_code == 200 and r.content[:2] in (b"\xff\xf3", b"\xff\xfb", b"ID")
            out["samples"][lang] = {
                "ok": ok, "status": r.status_code, "bytes": len(r.content),
                "duration_s": _mp3_seconds(r.content) if ok else 0.0,
                "wall_s": round(time.perf_counter() - t0, 2),
            }
        except Exception as exc:  # noqa: BLE001
            out["samples"][lang] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return out


def probe_gemini() -> dict:
    import bank.llm  # noqa: F401  (loads keys from sibling .env files, never printed)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    out: dict = {"provider": "gemini_tts", "keyless": False, "key_present": bool(key), "samples": {}}
    if not key:
        return out
    for model in ("gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"):
        t0 = time.perf_counter()
        body = {
            "contents": [{"parts": [{"text": "Say warmly: " + SAMPLES["en"]}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}},
            },
        }
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key}, json=body, timeout=45,
            )
            entry = {"status": r.status_code, "wall_s": round(time.perf_counter() - t0, 2)}
            if r.status_code == 200:
                data = r.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                inline = (parts[0].get("inlineData") if parts else None) or {}
                entry.update({"ok": bool(inline.get("data")), "mime": inline.get("mimeType", ""),
                              "b64_bytes": len(inline.get("data", ""))})
            else:
                entry["ok"] = False
                entry["error"] = r.text[:160].replace("\n", " ")
            out["samples"][model] = entry
        except Exception as exc:  # noqa: BLE001
            out["samples"][model] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return out


def probe_pollinations() -> dict:
    out: dict = {"provider": "pollinations", "keyless": True, "samples": {}}
    t0 = time.perf_counter()
    try:
        r = requests.post(
            "https://text.pollinations.ai/openai",
            json={"model": "openai-audio", "modalities": ["text", "audio"],
                  "audio": {"voice": "alloy", "format": "mp3"},
                  "messages": [{"role": "user", "content": "Say: " + SAMPLES["en"]}]},
            timeout=25,
        )
        out["samples"]["en"] = {"ok": r.status_code == 200 and len(r.content) > 1000,
                                "status": r.status_code, "bytes": len(r.content),
                                "ctype": r.headers.get("content-type", ""),
                                "wall_s": round(time.perf_counter() - t0, 2)}
        if r.status_code != 200:
            out["samples"]["en"]["error"] = r.text[:140].replace("\n", " ")
    except Exception as exc:  # noqa: BLE001
        out["samples"]["en"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return out


def main() -> None:
    result = {
        "probed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "Hosted NVIDIA integrate.api.nvidia.com exposes no TTS route (probed earlier: 33 models, none TTS). "
                "These are free hosted alternatives; no keys are stored in this artifact.",
        "providers": [probe_edge(), probe_gtranslate(), probe_gemini(), probe_pollinations()],
    }
    path = ROOT / "artifacts" / "free_tts_probe.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for p in result["providers"]:
        ok = [k for k, v in p["samples"].items() if v.get("ok")]
        print(f"{p['provider']:12s} ok={ok or 'NONE'} keyless={p['keyless']}")
        for k, v in p["samples"].items():
            print("   ", k, {kk: vv for kk, vv in v.items() if kk in
                             ("ok", "status", "bytes", "duration_s", "wall_s", "error", "mime")})
    print("wrote", path)


if __name__ == "__main__":
    main()
