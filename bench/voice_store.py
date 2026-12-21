"""Cached, ledgered Gnani STT/TTS access for Sahayak's voiced experiments.

Same design as the Vani project's `phase2/store.py`:
  * content-hash cache under `.cache/voice/` so a re-run costs 0 credits;
  * `set_offline(True)` -> cache only, no socket, no key read;
  * credit ledger at `artifacts/credit_ledger.json` with a provisional model
    (1 credit per audio second, min 1 per call) and a hard stop;
  * the API key is read inside this module from the environment or a
    repository `.env` file (the single line `GNANI_API_KEY=`), passed to
    `gnani_client`, and never printed, cached or written to an artifact.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import gnani_client as gc
from bank.audio import pcm_info, repair_wav, wav_duration_s

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("SAHAYAK_VOICE_CACHE") or (ROOT / ".cache" / "voice"))
AUDIO_DIR = CACHE / "audio"
JSON_DIR = CACHE / "json"
LEDGER_PATH = ROOT / "artifacts" / "credit_ledger.json"
LEDGER_LOG = CACHE / "ledger.jsonl"

#: Fresh key: balance is unknown (Gnani has no balance endpoint). The working stop
#: is deliberately conservative for the pre-registered voiced slice.
HARD_STOP_CREDITS = 5000
STOP_EST = float(os.environ.get("SAHAYAK_STOP_EST", "1200"))
MODEL = {"kind": "provisional", "credits_per_audio_second": 1.0, "min_credits_per_call": 1.0,
         "measured": False}

SEED = 20261220

_STATE: dict[str, Any] = {"offline": False}
_RECORD_CACHE_HITS = True
_LOCK = threading.Lock()
EXPERIMENT: contextvars.ContextVar[str] = contextvars.ContextVar("experiment", default="voice")


class CacheMiss(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class CallFailed(RuntimeError):
    pass


def set_offline(flag: bool) -> None:
    _STATE["offline"] = bool(flag)


def set_record_cache_hits(flag: bool) -> None:
    """UI replays should not rewrite the experiment ledger (live calls are still recorded)."""
    global _RECORD_CACHE_HITS
    _RECORD_CACHE_HITS = bool(flag)


def is_offline() -> bool:
    return bool(_STATE["offline"])


def _key() -> str:
    k = os.environ.get("GNANI_API_KEY", "").strip()
    if k:
        return k
    # Streamlit Community Cloud exposes secrets through st.secrets (not env vars).
    try:
        import streamlit as st  # type: ignore
        if "GNANI_API_KEY" in st.secrets:
            return str(st.secrets["GNANI_API_KEY"]).strip()
    except Exception:  # noqa: BLE001
        pass
    env = ROOT.parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("GNANI_API_KEY="):
                return line.split("=", 1)[1].strip()
    return ""


def h(*parts: Any) -> str:
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


def audio_sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


for _d in (AUDIO_DIR, JSON_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def est_credits(audio_s: float) -> float:
    return max(MODEL["min_credits_per_call"], MODEL["credits_per_audio_second"] * audio_s)


def _empty_ledger() -> dict:
    return {
        "model": MODEL, "hard_stop_credits": HARD_STOP_CREDITS,
        "working_stop_est": STOP_EST,
        "note": ("New Gnani key (2026-12-20). Gnani exposes no balance/usage endpoint; "
                 "'est_credits' = provisional model applied to measured audio seconds. "
                 "NOT a measured spend."),
        "total": {"calls": 0, "failed_calls": 0, "cache_hits": 0, "est_credits": 0.0},
        "by_experiment": {},
    }


def _load_ledger() -> dict:
    if LEDGER_PATH.exists():
        try:
            return json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return _empty_ledger()


def _save_ledger(led: dict) -> None:
    led["working_stop_est"] = STOP_EST
    led["total"]["est_credits"] = round(led["total"]["est_credits"], 2)
    for e in led["by_experiment"].values():
        for k in ("est_credits", "stt_audio_s", "tts_audio_s"):
            e[k] = round(e.get(k, 0.0), 2)
    led["remaining_to_working_stop_est"] = round(STOP_EST - led["total"]["est_credits"], 2)
    LEDGER_PATH.parent.mkdir(exist_ok=True)
    LEDGER_PATH.write_text(json.dumps(led, ensure_ascii=False, indent=1), encoding="utf-8")


def ledger() -> dict:
    return _load_ledger()


def spent_est() -> float:
    return float(_load_ledger()["total"]["est_credits"])


def _check_budget(next_est: float) -> None:
    spent = spent_est()
    if spent + next_est > STOP_EST:
        raise BudgetExceeded(
            f"working stop {STOP_EST:.0f} est-credits would be crossed "
            f"(spent {spent:.1f} + next {next_est:.1f}); hard stop is {HARD_STOP_CREDITS}")


def _record(kind: str, *, audio_s: float = 0.0, chars: int = 0, ok: bool = True,
            cached: bool = False, extra: dict | None = None) -> None:
    if is_offline():
        return
    if cached and not _RECORD_CACHE_HITS:
        return
    with _LOCK:
        led = _load_ledger()
        exp = led["by_experiment"].setdefault(EXPERIMENT.get(), {
            "stt_calls": 0, "tts_calls": 0, "failed_calls": 0, "cache_hits": 0,
            "stt_audio_s": 0.0, "tts_audio_s": 0.0, "tts_chars": 0, "est_credits": 0.0})
        if cached:
            exp["cache_hits"] += 1
            led["total"]["cache_hits"] += 1
        else:
            cost = est_credits(audio_s) if ok else est_credits(0.0)
            exp[f"{kind}_calls"] += 1
            exp[f"{kind}_audio_s"] += audio_s
            exp["tts_chars"] += chars
            exp["est_credits"] += cost
            led["total"]["calls"] += 1
            led["total"]["est_credits"] += cost
            if not ok:
                exp["failed_calls"] += 1
                led["total"]["failed_calls"] += 1
            with LEDGER_LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(time.time(), 1), "exp": EXPERIMENT.get(),
                                    "kind": kind, "audio_s": round(audio_s, 2), "chars": chars,
                                    "ok": ok, "est": round(cost, 2), **(extra or {})}) + "\n")
        _save_ledger(led)


@dataclass
class TTSOut:
    audio: bytes
    meta: dict
    cached: bool

    @property
    def duration_s(self) -> float:
        return wav_duration_s(self.audio)


def tts(text: str, language: str, *, voice: str = "Shivani", rate: int = 16000,
        rep: int = 0, model: str = "timbre-v3.0") -> TTSOut:
    text = text.strip()
    k = h("tts", model, voice, language, rate, text, rep)
    wav_p, js_p = AUDIO_DIR / f"tts_{k}.wav", JSON_DIR / f"tts_{k}.json"
    if wav_p.exists() and js_p.exists():
        _record("tts", cached=True)
        return TTSOut(wav_p.read_bytes(), json.loads(js_p.read_text(encoding="utf-8")), True)
    if is_offline():
        raise CacheMiss(f"tts not cached: {language} {text[:40]!r}")
    _check_budget(est_credits(len(text) * 0.08))
    t0 = time.perf_counter()
    try:
        syn = gc.synthesize(text, voice=voice, model=model, language=language,
                            api_key=_key(), sample_rate=rate)
    except Exception as exc:  # noqa: BLE001
        _record("tts", ok=False, chars=len(text))
        raise CallFailed(f"TTS error: {type(exc).__name__}: {str(exc)[:160]}") from exc
    wall = time.perf_counter() - t0
    audio = repair_wav(syn.audio) if syn.audio else b""
    info = pcm_info(audio)
    if not audio or not info["ok"] or info["duration_s"] <= 0:
        _record("tts", ok=False, chars=len(text))
        raise CallFailed("TTS returned no decodable audio")
    meta = {"text": text, "language": language, "voice": voice, "model": model, "rate": rate,
            "rung": syn.rung, "served_model": syn.model, "chars": len(text),
            "duration_s": round(info["duration_s"], 3), "wall_s": round(wall, 3),
            "attempts": len(syn.attempts), "rep": rep}
    wav_p.write_bytes(audio)
    js_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    _record("tts", audio_s=info["duration_s"], chars=len(text), extra={"rung": syn.rung})
    return TTSOut(audio, meta, False)


@dataclass
class STTOut:
    text: str
    detected: str | None
    processing_s: float
    e2e_s: float
    wall_s: float
    raw: dict
    cached: bool


def stt(audio: bytes, *, language_code: str = "indic-auto", fmt: str | None = None,
        rep: int = 0, model: str = "prisma-v3.0", filename: str = "audio.wav") -> STTOut:
    k = h("stt", model, language_code, fmt, rep, audio_sha(audio))
    js_p = JSON_DIR / f"stt_{k}.json"
    if js_p.exists():
        d = json.loads(js_p.read_text(encoding="utf-8"))
        _record("stt", cached=True)
        return STTOut(d["text"], d.get("detected"), d.get("processing_s", 0.0),
                      d.get("e2e_s", 0.0), d.get("wall_s", 0.0), d.get("raw", {}), True)
    if is_offline():
        raise CacheMiss(f"stt not cached: {language_code}/{fmt} {audio_sha(audio)[:10]}")
    dur = wav_duration_s(audio)
    _check_budget(est_credits(dur))
    t0 = time.perf_counter()
    try:
        tr = gc.transcribe(audio, filename=filename, language_code=language_code,
                           model=model, output_format=fmt, api_key=_key())
    except Exception as exc:  # noqa: BLE001
        _record("stt", ok=False)
        raise CallFailed(f"STT error: {type(exc).__name__}: {str(exc)[:160]}") from exc
    wall = time.perf_counter() - t0
    d = {"text": tr.text or "", "detected": tr.detected_language,
         "processing_s": tr.processing_time or 0.0, "e2e_s": tr.end_to_end_latency or 0.0,
         "wall_s": round(wall, 3), "audio_s": round(dur, 3), "audio_sha": audio_sha(audio),
         "language_code": language_code, "format": fmt, "model": model, "rep": rep,
         "raw": tr.raw}
    js_p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    _record("stt", audio_s=dur)
    return STTOut(d["text"], d["detected"], d["processing_s"], d["e2e_s"], wall, tr.raw, False)
