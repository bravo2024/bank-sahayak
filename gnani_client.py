"""Gnani AI speech client — STT (Prisma v3.0) + TTS (Timbre).

Design constraints, all verified live (see FINDINGS.md):
  * The programme key allows exactly ONE in-flight request across STT/TTS/Batch, and
    429s come back without a Retry-After header. Every call therefore goes through one
    process-wide semaphore + exponential backoff.
  * Colliding on that limit does not always yield a clean 429. An in-flight synthesis
    can die as `500 No audio generated during synthesis`, which looks like a content
    error but is really a swallowed rate limit. Both are retried here.
  * Every native Indic script synthesises fine (hi/ta/bn/gu/te/kn/ml/mr/pa). There is
    no script-based fallback ladder; the fallback that matters is voice -> model
    downgrade when a specific voice/model combination is rejected.

No Streamlit imports here on purpose: this module is reusable and testable.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import requests

BASE_URL = "https://api.vachana.ai"
STT_URL = f"{BASE_URL}/stt/v3"
TTS_URL = f"{BASE_URL}/api/v1/tts/inference"
BATCH_URL = f"{BASE_URL}/stt/v3/batch/jobs"

DEFAULT_TIMEOUT = 120

# One in-flight request per key. Shared by STT, TTS and Batch, exactly as the
# platform enforces it.
_GATE = threading.Semaphore(1)


class GnaniError(RuntimeError):
    """Any API failure, carrying the HTTP status and parsed body when available."""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body

    @property
    def error_code(self) -> str | None:
        if isinstance(self.body, dict):
            detail = self.body.get("detail")
            if isinstance(detail, dict):
                return detail.get("error_code")
            return self.body.get("error_code")
        return None


class RateLimited(GnaniError):
    """HTTP 429 — the single-concurrency limit was hit."""


class SynthesisFailed(GnaniError):
    """TTS returned 200/500 without usable audio."""


def _api_key(explicit: str | None = None) -> str:
    key = explicit or os.environ.get("GNANI_API_KEY")
    if not key:
        raise GnaniError(
            "GNANI_API_KEY is not set. Export it or pass api_key= explicitly."
        )
    return key.strip()


def _parse_json(raw: bytes) -> Any:
    """Decode defensively: the API is UTF-8, Windows defaults are not."""
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"raw": raw.decode("utf-8", errors="replace")[:2000]}


#: Overall wall-clock budget for one logical call (all retries included). Without it,
#: 3 TTS attempts x 4 `_request` attempts with exponential backoff could block the
#: Streamlit UI for over a minute.
DEFAULT_DEADLINE_S = 30.0


def _request(
    method: str,
    url: str,
    *,
    api_key: str,
    retries: int = 4,
    backoff: float = 1.5,
    deadline: float | None = None,
    **kwargs: Any,
) -> requests.Response:
    """Single serialised request with 429 + network-error backoff.

    `deadline` is an absolute `time.monotonic()` instant; no attempt starts, and no
    backoff sleeps, past it. Connection errors and timeouts are retried and, if they
    persist, raised as `GnaniError` (never as a raw `requests` exception).
    """
    headers = dict(kwargs.pop("headers", {}))
    headers["X-API-Key-ID"] = api_key
    base_timeout = kwargs.pop("timeout", DEFAULT_TIMEOUT)

    last: Exception | None = None
    for attempt in range(retries):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            break
        timeout = base_timeout if remaining is None else max(2.0, min(base_timeout, remaining))
        try:
            with _GATE:
                resp = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last = GnaniError(f"network error: {type(exc).__name__}: {exc}"[:300])
            last.__cause__ = exc
        except requests.RequestException as exc:      # malformed URL, TLS, etc.: not retryable
            raise GnaniError(f"request error: {type(exc).__name__}: {exc}"[:300]) from exc
        else:
            if resp.status_code != 429:
                return resp
            last = RateLimited(
                "rate limited (429); the key allows ~1 concurrent request",
                status=429,
                body=_parse_json(resp.content),
            )
        sleep = backoff * (2**attempt)
        if deadline is not None and time.monotonic() + sleep >= deadline:
            break
        if attempt < retries - 1:
            time.sleep(sleep)
    if last is None:
        raise GnaniError("deadline exceeded before the request could start")
    raise last


def _check(resp: requests.Response, what: str, ok: tuple[int, ...] = (200, 201)) -> Any:
    """Parse a JSON response and raise `GnaniError` on any non-success status."""
    body = _parse_json(resp.content)
    if resp.status_code not in ok:
        raise GnaniError(f"{what} failed ({resp.status_code}): {body}",
                         status=resp.status_code, body=body)
    return body


# --------------------------------------------------------------------------- #
# Speech to text
# --------------------------------------------------------------------------- #


@dataclass
class Transcript:
    text: str
    model: str
    detected_language: str | None = None
    processing_time: float | None = None
    end_to_end_latency: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def transcribe(
    audio: bytes | str | Path,
    *,
    filename: str | None = None,
    language_code: str = "indic-auto",
    model: str = "prisma-v3.0",
    output_format: str | None = None,
    keyterms: Iterable[str] | None = None,
    topic: str | None = None,
    previous_text: str | None = None,
    speaker_names: Iterable[str] | None = None,
    substitution_map: list[dict[str, Any]] | None = None,
    api_key: str | None = None,
    deadline_s: float = DEFAULT_DEADLINE_S,
) -> Transcript:
    """Transcribe <=30 s of audio through the REST endpoint.

    output_format: None/verbatim | "transcribe" | "codemix" | "transliterate".
    `transliterate` returns Latin letters and needs no language_code.
    """
    if isinstance(audio, (str, Path)):
        path = Path(audio)
        data = path.read_bytes()
        filename = filename or path.name
    else:
        data = audio
        filename = filename or "audio.wav"

    if output_format == "transliterate" and model != "prisma-v3.0":
        raise ValueError("format=transliterate is available on prisma-v3.0 only")

    form: dict[str, Any] = {"model": model, "language_code": language_code}
    if output_format:
        form["format"] = output_format
    if keyterms:
        form["keyterms"] = json.dumps(list(keyterms), ensure_ascii=False)
    if topic:
        form["topic"] = topic
    if previous_text:
        form["previous_text"] = previous_text
    if speaker_names:
        form["speaker_names"] = json.dumps(list(speaker_names), ensure_ascii=False)
    if substitution_map:
        form["enable_substitution"] = "true"
        form["substitution_map"] = json.dumps(substitution_map, ensure_ascii=False)

    resp = _request(
        "POST",
        STT_URL,
        api_key=_api_key(api_key),
        deadline=time.monotonic() + deadline_s,
        files={"audio_file": (filename, data, "application/octet-stream")},
        data=form,
    )
    body = _parse_json(resp.content)
    if resp.status_code != 200 or not isinstance(body, dict) or not body.get("success"):
        raise GnaniError(
            f"STT failed ({resp.status_code}): {body}", status=resp.status_code, body=body
        )
    return Transcript(
        text=body.get("transcript", ""),
        model=body.get("model", model),
        detected_language=body.get("detected_language_code"),
        processing_time=body.get("processing_time"),
        end_to_end_latency=body.get("end_to_end_latency"),
        raw=body,
    )


# --------------------------------------------------------------------------- #
# Text to speech
# --------------------------------------------------------------------------- #

#: Timbre v3.0 voices (docs: "Available Voices"). Every v3.0 voice speaks all 10
#: languages and supports audio tags.
TTS_V3_VOICES = [
    "Shivani", "Lakshmi", "Kalpana", "Chetana", "Vasudha", "Riyaa", "Tarika",   # female
    "Avinash", "Shubham", "Prakash", "Devansh", "Yashraj", "Harshad",           # male
]

#: Timbre v2.5 is the compatibility rung. Each v2.5 voice has ONE preferred language, so
#: the voice must follow the language (an earlier version always sent "Nalini", a Hindi
#: voice, whatever the language). One voice per language, taken from the docs table
#: "Preferred voices by language". A language missing here has no v2.5 voice and the rung
#: is skipped rather than synthesised in the wrong voice.
V25_VOICE_FOR_LANGUAGE: dict[str, str] = {
    "en-IN": "Kaveri", "hi-IN": "Nalini", "hi-en": "Poorvi", "ta-IN": "Asmita",
    "te-IN": "Suhana", "kn-IN": "Saanvi", "ml-IN": "Reshma", "mr-IN": "Zahira",
    "bn-IN": "Kirra", "gu-IN": "Falak", "pa-IN": "Mehuli",
}
#: "auto" has no preferred voice; the v2.5 rung treats it as Hindi (the project's primary
#: language) and says so in `attempts`.
V25_LANGUAGE = {"auto": "hi-IN"}


def _fallback_worthy(exc: GnaniError) -> bool:
    """Only server-side/collision failures justify downgrading the model.

    A 4xx (our payload, bad voice, bad language) is OUR bug: falling back to v2.5 would
    silently ship a lower-quality voice and hide it. 429 is a collision, 5xx is the
    swallowed-rate-limit artefact, and a 200 with zero bytes is an empty synthesis.
    Network errors (status None) are not retried on another model; they would fail
    the same way.
    """
    st = exc.status
    return st == 429 or st == 200 or (st is not None and st >= 500)


def _synthesize_once(
    text: str, *, voice: str, model: str, language: str, api_key: str,
    deadline: float | None = None, **audio: Any
) -> bytes:
    payload = {
        "text": text,
        "voice": voice,
        "model": model,
        "language": language,
        "audio_config": {
            "sample_rate": 16000,
            "num_channels": 1,
            "sample_width": 2,
            "encoding": "linear_pcm",
            "container": "wav",
            **audio,
        },
    }
    # The 500 "No audio generated" is a swallowed rate limit, so it is retried here
    # before the caller ever sees it.
    last: GnaniError | None = None
    for attempt in range(3):
        if deadline is not None and time.monotonic() >= deadline:
            break
        resp = _request("POST", TTS_URL, api_key=api_key, json=payload, deadline=deadline)
        ctype = resp.headers.get("content-type", "")
        if resp.status_code == 200 and ctype.startswith("audio/"):
            if resp.content:
                return resp.content
            last = SynthesisFailed("TTS returned 200 with zero bytes", status=200)
        else:
            body = _parse_json(resp.content)
            last = SynthesisFailed(
                f"TTS failed ({resp.status_code}): {body}",
                status=resp.status_code,
                body=body,
            )
            # Only the collision artifacts are worth retrying; 400s are our fault.
            if resp.status_code not in (500, 502, 503, 504):
                raise last
        sleep = 1.2 * (attempt + 1)
        if deadline is not None and time.monotonic() + sleep >= deadline:
            break
        time.sleep(sleep)
    raise last or SynthesisFailed("TTS deadline exceeded before a request could start")


@dataclass
class Synthesis:
    audio: bytes
    rung: str
    model: str
    voice: str
    language: str
    text_used: str
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.audio)

    @property
    def sha(self) -> str:
        return hashlib.sha256(self.audio).hexdigest() if self.audio else ""


def synthesize(
    text: str,
    *,
    voice: str = "Shivani",
    model: str = "timbre-v3.0",
    language: str = "auto",
    api_key: str | None = None,
    deadline_s: float = DEFAULT_DEADLINE_S,
    **audio: Any,
) -> Synthesis:
    """Synthesise speech, falling back to Timbre v2.5 only on server/collision failures.

    Native Indic script works on both models, so the ladder is about model/voice
    compatibility, not script:
      1. requested model + requested voice
      2. timbre-v2.5 + the v2.5 voice whose preferred language matches (skipped if the
         language has none)

    Every rung, including failures, is recorded in `.attempts` for the UI. The whole
    call (all rungs, retries and backoff) is bounded by `deadline_s`.
    """
    key = _api_key(api_key)
    attempts: list[dict[str, Any]] = []
    text = text.strip()
    if not text:
        return Synthesis(
            audio=b"", rung="none", model=model, voice=voice, language=language,
            text_used="", attempts=[{"rung": "input", "ok": False, "error": "empty text"}],
        )

    deadline = time.monotonic() + deadline_s
    plan: list[tuple[str, str, str, str]] = [("requested", model, voice, language)]
    if model != "timbre-v2.5":
        v25_lang = V25_LANGUAGE.get(language, language)
        v25_voice = V25_VOICE_FOR_LANGUAGE.get(v25_lang)
        if v25_voice:
            plan.append(("compat-v2.5", "timbre-v2.5", v25_voice, v25_lang))
        else:
            attempts.append({"rung": "compat-v2.5", "ok": False, "skipped": True,
                             "error": f"no Timbre v2.5 voice for language {language!r}"})

    for idx, (rung, mdl, vc, lang) in enumerate(plan):
        try:
            audio_bytes = _synthesize_once(
                text, voice=vc, model=mdl, language=lang, api_key=key,
                deadline=deadline, **audio
            )
        except GnaniError as exc:      # SynthesisFailed, RateLimited, network errors
            attempts.append(
                {
                    "rung": rung,
                    "ok": False,
                    "model": mdl,
                    "voice": vc,
                    "language": lang,
                    "status": exc.status,
                    "error": exc.error_code or str(exc)[:200],
                }
            )
            if not _fallback_worthy(exc):
                attempts.append({"rung": "fallback", "ok": False, "skipped": True,
                                 "error": "not falling back: error is not a server/"
                                          "collision failure (a 4xx is our request)"})
                break
            continue
        attempts.append(
            {"rung": rung, "ok": True, "model": mdl, "voice": vc,
             "language": lang, "bytes": len(audio_bytes)}
        )
        return Synthesis(
            audio=audio_bytes, rung=rung, model=mdl, voice=vc,
            language=lang, text_used=text, attempts=attempts,
        )

    return Synthesis(
        audio=b"", rung="none", model=model, voice=voice, language=language,
        text_used=text, attempts=attempts,
    )


def romanize_text_only(text: str) -> str:
    """Best-effort Romanisation of native text without any audio.

    Prisma romanises *speech*, so typed text has no server lane. This small
    Devanagari->Latin table is enough for the demo vocabulary and the app labels
    the result as approximate unless it came from Prisma's transliterate lane.
    """
    return _devanagari_to_latin(text)


# Minimal Devanagari -> Latin map. Deliberately small; the app labels output as
# "approximate" unless it came from Prisma's own transliterate lane.
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
}
_DEV_MATRA = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
}
_DEV_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
}
#: consonant + nukta (U+093C). Written as base letter + combining nukta after NFC, so the
#: old dict keys such as "क़" (two codepoints) never matched a per-character loop.
_DEV_NUKTA = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f"}
_NUKTA = "\u093c"
_DEV_MISC = {"ं": "n", "ँ": "n", "ः": "h", "्": "", "।": ".", "॥": "."}
_VIRAMA = "\u094d"
#: marks after which a consonant's inherent "a" IS pronounced (not word-final)
_KEEPS_A = set("ंँः")


def _is_dev_letter(ch: str) -> bool:
    return bool(ch) and "\u0900" <= ch <= "\u097f" and ch not in "।॥"


def _devanagari_to_latin(text: str) -> str:
    """Approximate Devanagari -> Latin.

    Handles the nukta (consonant + U+093C), keeps the inherent "a" before anusvara
    ("कं" -> "kan", not "kn"), and drops it at the end of a word ("कर" -> "kar").
    Still a demo-vocabulary table, so the app labels the result "approximate".
    """
    text = unicodedata.normalize("NFC", text)
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in _DEV_VOWELS:
            out.append(_DEV_VOWELS[ch])
        elif ch in _DEV_MATRA:
            out.append(_DEV_MATRA[ch])
        elif ch in _DEV_CONS:
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt == _NUKTA:
                out.append(_DEV_NUKTA.get(ch, _DEV_CONS[ch]))
                i += 1
                nxt = text[i + 1] if i + 1 < n else ""
            else:
                out.append(_DEV_CONS[ch])
            if nxt in _KEEPS_A or nxt in _DEV_VOWELS or (
                _is_dev_letter(nxt) and nxt not in _DEV_MATRA and nxt != _VIRAMA
                and nxt != _NUKTA
            ):
                out.append("a")
        elif ch == _NUKTA:
            pass
        elif ch in _DEV_MISC:
            out.append(_DEV_MISC[ch])
        else:
            out.append(ch)
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------- #
# Batch speech to text
# --------------------------------------------------------------------------- #


class BatchClient:
    """Minimal batch client: create -> start -> wait -> files -> transcript.

    Batch is the only way past the 30 s REST cap (4 h per file, 100 files per job),
    and it is where diarization and denoising live.
    """

    def __init__(self, api_key: str | None = None):
        self._key = _api_key(api_key)

    def create_job(
        self, files: Iterable[str | Path], *, config: dict[str, Any]
    ) -> dict[str, Any]:
        paths = [Path(f) for f in files]
        if not paths:
            raise ValueError("create_job needs at least one file")
        handles = [
            ("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in paths
        ]
        resp = _request(
            "POST",
            BATCH_URL,
            api_key=self._key,
            files=handles,
            data={"config": json.dumps(config, ensure_ascii=False)},
        )
        body = _parse_json(resp.content)
        if resp.status_code not in (200, 201):
            raise GnaniError(
                f"batch create failed ({resp.status_code}): {body}",
                status=resp.status_code,
                body=body,
            )
        return body

    def start(self, job_id: str) -> dict[str, Any]:
        resp = _request("POST", f"{BATCH_URL}/{job_id}/start", api_key=self._key)
        return _check(resp, "batch start")

    def status(self, job_id: str) -> dict[str, Any]:
        resp = _request("GET", f"{BATCH_URL}/{job_id}", api_key=self._key)
        return _check(resp, "batch status")

    def wait(
        self, job_id: str, *, timeout: float = 300, interval: float = 2.0
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        terminal = {"COMPLETED", "FAILED", "CANCELLED", "PARTIALLY_COMPLETED"}
        while time.monotonic() < deadline:
            st = self.status(job_id)
            if st.get("status") in terminal:
                return st
            time.sleep(interval)
        raise GnaniError(f"batch job {job_id} did not finish within {timeout}s")

    def files(self, job_id: str) -> list[dict[str, Any]]:
        resp = _request("GET", f"{BATCH_URL}/{job_id}/files", api_key=self._key)
        body = _check(resp, "batch files")
        return body.get("data", []) if isinstance(body, dict) else []

    def transcript(self, transcript_url: str) -> dict[str, Any]:
        """Fetch a transcript document from its presigned URL (no auth needed)."""
        try:
            resp = requests.get(transcript_url, timeout=DEFAULT_TIMEOUT)
        except requests.RequestException as exc:
            raise GnaniError(f"transcript download failed: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise GnaniError(
                f"transcript download failed ({resp.status_code})",
                status=resp.status_code,
            )
        return _parse_json(resp.content)

    def cancel(self, job_id: str, reason: str = "cancelled by client") -> dict[str, Any]:
        resp = _request(
            "POST",
            f"{BATCH_URL}/{job_id}/cancel",
            api_key=self._key,
            json={"reason": reason},
        )
        return _check(resp, "batch cancel")
