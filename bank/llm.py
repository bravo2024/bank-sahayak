"""Provider-agnostic LLM access with an ordered fallback chain.

WHY THIS EXISTS
---------------
The dialogue policy needs to understand paraphrases that a keyword lexicon misses
("mera net pack khatam ho gaya" vs "डेटा खत्म"). An LLM fixes that. But a demo that
dies because a free endpoint is rate-limited in front of a judge is worse than no LLM
at all. So the brain is a *chain*, and speech never depends on it:

    Tier 1  NVIDIA NIM          free, OpenAI-compatible, nemotron (probed 2026-11-10)
    Tier 2  Google Gemini       free tier, OpenAI-compatible endpoint
    Tier 3  Groq                free, very fast (blocked from some networks)
    Tier 4  any OpenAI-compatible endpoint configured by the operator
    Tier 5  deterministic lexicon policy   (agent/dialogue.py) — always available

Model IDs are probed, not assumed. On 2026-11-10 `nvidia/nemotron-3.5-bolt-e4b` answered
in ~1 s, `gemini-2.5-flash` in ~2 s, while `openai/gpt-oss-20b` and `google/gemma-4-31b-it`
timed out at 60 s and `meta/llama-3.3-70b-instruct` had been retired (HTTP 410). Only the
models that answer are kept in the chain, because a dead first entry costs 20 s per turn.
The Hugging Face router was also tried: it answers HTTP 402 (pre-paid credits required) on
this account, so it is not a tier here.

THE SAFETY PRINCIPLE
--------------------
The LLM only ever **proposes** `{intent, tool, args}`. It never executes anything.
Every proposal is validated against a tool whitelist and then run through the
deterministic state machine in `dialogue.py`, which owns the consent gate. So no model
output can charge a customer without an explicit "yes" — that invariant is enforced in
code, not in a prompt.

IMPLEMENTATION NOTES
--------------------
* `urllib` only. No `openai` SDK, no extra dependency, works on a bare Streamlit box.
* Circuit breaker: a provider that fails is skipped for `COOLDOWN_S` instead of being
  retried on every turn, so one dead endpoint does not add latency to every call.
* Model IDs on free tiers come and go (a key can list a model and still 404 on chat),
  so the chain tries a short ordered list and remembers what actually worked.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    models: tuple[str, ...]
    key_env: str
    note: str = ""


#: Ordered. NVIDIA first: it is the only free tier with no card requirement, and the one
#: model that answered every probe in under a second.
PROVIDERS: tuple[Provider, ...] = (
    Provider(
        name="nvidia",
        base_url="https://integrate.api.nvidia.com/v1",
        # Probed 2026-11-10. gpt-oss-20b and gemma-4-31b-it time out at 60 s and
        # llama-3.3-70b-instruct returns HTTP 410 (retired), so they are not listed: a dead
        # first entry costs a 20 s timeout on every single turn.
        models=("nvidia/nemotron-3.5-bolt-e4b",),
        key_env="NVIDIA_API_KEY",
        note="free tier: 40 req/min, 10k req/day, no card",
    ),
    Provider(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        # Gemini speaks the OpenAI chat-completions dialect, json_object included.
        models=("gemini-2.5-flash",),
        key_env="GEMINI_API_KEY",
        note="free tier; ~2 s per short classification",
    ),
    Provider(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        models=("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
        key_env="GROQ_API_KEY",
        note="free tier, very fast (Cloudflare 1010 blocks some networks)",
    ),
    Provider(
        name="openai-compatible",
        base_url=os.environ.get("LLM_BASE_URL", ""),
        models=(os.environ.get("LLM_MODEL", ""),),
        key_env="LLM_API_KEY",
        note="operator-supplied fallback (Ollama, vLLM, OpenRouter, …)",
    ),
)

COOLDOWN_S = 120.0        # skip a provider this long after a hard failure
TIMEOUT_S = 10.0          # interactive UI: fail fast and fall back to the lexicon

#: Optional hard cap on real HTTP attempts for the whole process. Zero means no cap.
#: A public demo sets this so a stranger cannot spend the free tier: once it is reached
#: every call fails fast and the dialogue falls back to the lexicon, which always works.
CALL_CAP = int(os.environ.get("SAHAYAK_LLM_CALL_CAP", "0") or "0")
_CALLS = {"used": 0}


def _load_keys_from_files() -> None:
    """Pick up LLM keys from the sibling projects' local .env files (never printed)."""
    from pathlib import Path

    here = Path(__file__).resolve()
    candidates = (
        here.parents[2] / "gnani" / ".env",      # company_projects/gnani/.env
        here.parents[3] / ".env",                # repository root .env
    )
    wanted = {p.key_env for p in PROVIDERS if p.key_env}
    for path in candidates:
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in wanted and not os.environ.get(k):
                os.environ[k] = v.strip()


_load_keys_from_files()


def options() -> list[dict]:
    """Selectable (provider, model) pairs for the UI, for every configured key."""
    out = []
    for p in PROVIDERS:
        if not _key(p.key_env) or not p.base_url:
            continue
        for m in p.models:
            if m:
                out.append({"provider": p.name, "model": m, "key_env": p.key_env,
                            "label": f"{p.name} · {m}"})
    return out


def chat_provider(provider: str, model: str, messages: list[dict[str, str]], *,
                  temperature: float = 0.0, max_tokens: int = 120,
                  json_mode: bool = True) -> ChatResult:
    """Call one specific provider/model (user-selected), no fallback chain."""
    p = next((x for x in PROVIDERS if x.name == provider), None)
    if p is None:
        return ChatResult(text="", provider=provider, model=model, latency_s=0.0,
                          attempts=[Attempt(provider, model, False, 0.0, "unknown provider")])
    key = _key(p.key_env)
    if not key:
        return ChatResult(text="", provider=provider, model=model, latency_s=0.0,
                          attempts=[Attempt(provider, model, False, 0.0, "no key")])
    payload: dict[str, Any] = {
        "model": model, "messages": messages, "temperature": temperature,
        "max_tokens": max_tokens, "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    t0 = time.time()
    try:
        _CALLS["used"] += 1
        resp = _post(f"{p.base_url.rstrip('/')}/chat/completions", payload, key)
        text = _extract_text(resp)
        dt = time.time() - t0
        if not text:
            raise ValueError("empty completion")
        return ChatResult(text=text, provider=provider, model=model, latency_s=dt,
                          attempts=[Attempt(provider, model, True, dt)])
    except Exception as e:  # noqa: BLE001
        dt = time.time() - t0
        detail = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else str(e)
        return ChatResult(text="", provider=provider, model=model, latency_s=dt,
                          attempts=[Attempt(provider, model, False, dt, detail[:160])])


def calls_used() -> int:
    return int(_CALLS["used"])


# --------------------------------------------------------------------------- #
# Telemetry — every call is recorded so the UI can show which tier answered
# --------------------------------------------------------------------------- #

@dataclass
class Attempt:
    provider: str
    model: str
    ok: bool
    latency_s: float
    error: str = ""


@dataclass
class ChatResult:
    text: str
    provider: str
    model: str
    latency_s: float
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.text)


class _Breaker:
    """Minimal circuit breaker keyed by provider name."""

    def __init__(self) -> None:
        self.down: dict[str, float] = {}

    def available(self, name: str) -> bool:
        until = self.down.get(name)
        if until is None:
            return True
        if time.time() >= until:
            del self.down[name]
            return True
        return False

    def trip(self, name: str) -> None:
        self.down[name] = time.time() + COOLDOWN_S

    def reset(self, name: str) -> None:
        self.down.pop(name, None)

    def snapshot(self) -> dict[str, float]:
        now = time.time()
        return {k: round(v - now, 1) for k, v in self.down.items() if v > now}


BREAKER = _Breaker()


def _key(env: str) -> str:
    return os.environ.get(env, "").strip()


def configured_providers() -> list[Provider]:
    """Providers that actually have a key set in this environment."""
    out = []
    for p in PROVIDERS:
        if not _key(p.key_env):
            continue
        if not p.base_url:
            continue
        out.append(p)
    return out


def chain_status() -> list[dict]:
    """Human-readable health of the fallback chain — shown in the app."""
    rows = []
    for p in PROVIDERS:
        has_key = bool(_key(p.key_env))
        rows.append(
            {
                "provider": p.name,
                "key_env": p.key_env,
                "configured": has_key,
                "base_url": p.base_url or "(not set)",
                "model": next((m for m in p.models if m), "(not set)"),
                "down_for_s": BREAKER.snapshot().get(p.name, 0.0),
                "note": p.note,
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

def _post(url: str, payload: dict, key: str) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        body = r.read().decode("utf-8", "replace")
    start = body.find("{")
    if start > 0:                     # some gateways prepend BOM/whitespace
        body = body[start:]
    return json.loads(body)


def _extract_text(resp: dict) -> str:
    try:
        return (resp["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def chat(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.0,
    max_tokens: int = 400,
    json_mode: bool = False,
    require_models: bool = True,
) -> ChatResult:
    """Try each configured provider in order; return the first success."""
    attempts: list[Attempt] = []
    providers = configured_providers()
    if not providers:
        return ChatResult(text="", provider="none", model="", latency_s=0.0,
                          attempts=[Attempt("none", "", False, 0.0,
                                            "no LLM provider key configured")])
    if CALL_CAP and _CALLS["used"] >= CALL_CAP:
        return ChatResult(text="", provider="none", model="", latency_s=0.0,
                          attempts=[Attempt("cap", "", False, 0.0,
                                            f"VANI_LLM_CALL_CAP={CALL_CAP} reached")])

    for p in providers:
        key = _key(p.key_env)
        if not BREAKER.available(p.name):
            attempts.append(Attempt(p.name, "", False, 0.0,
                                    f"circuit open ({BREAKER.snapshot().get(p.name)}s)"))
            continue

        for model in [m for m in p.models if m]:
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": False,
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}

            t0 = time.time()
            try:
                _CALLS["used"] += 1
                resp = _post(f"{p.base_url.rstrip('/')}/chat/completions", payload, key)
                text = _extract_text(resp)
                dt = time.time() - t0
                if not text:
                    raise ValueError("empty completion")
                BREAKER.reset(p.name)
                attempts.append(Attempt(p.name, model, True, dt))
                return ChatResult(text=text, provider=p.name, model=model,
                                  latency_s=dt, attempts=attempts)
            except urllib.error.HTTPError as e:
                dt = time.time() - t0
                detail = f"HTTP {e.code}"
                try:
                    detail += " " + e.read().decode("utf-8", "replace")[:160]
                except Exception:
                    pass
                attempts.append(Attempt(p.name, model, False, dt, detail))
                # 429/5xx = provider-level problem -> stop trying other models there.
                if e.code in (401, 402, 403):
                    BREAKER.trip(p.name)
                    break
                if e.code == 429:
                    break
            except Exception as e:                     # noqa: BLE001
                attempts.append(Attempt(p.name, model, False,
                                        time.time() - t0, str(e)[:160]))

        # Open the breaker only if this provider was actually attempted and every
        # attempt failed. The previous condition also fired for a provider that had no
        # model configured, so it was marked down without ever being tried.
        mine = [a for a in attempts if a.provider == p.name]
        if mine and all(not a.ok for a in mine):
            BREAKER.trip(p.name)

    return ChatResult(text="", provider="none", model="", latency_s=0.0,
                      attempts=attempts)


# --------------------------------------------------------------------------- #
# JSON coercion — LLMs wrap JSON in prose or fences despite instructions
# --------------------------------------------------------------------------- #

def parse_json_object(text: str) -> dict | None:
    """Extract the first JSON object from a possibly messy completion."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    # Fall back to brace matching so trailing commentary does not defeat us.
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start:i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return None
