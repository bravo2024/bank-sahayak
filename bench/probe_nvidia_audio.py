"""Probe NVIDIA NIM for hosted speech/TTS models (read-only list, then one tiny TTS).

Run: python -m bench.probe_nvidia_audio
Key: NVIDIA_API_KEY from env or company_projects/gnani/.env (never printed).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
ENV_CANDIDATES = (ROOT.parent / "gnani" / ".env", ROOT.parents[1] / ".env")


def _key() -> str:
    import os
    k = os.environ.get("NVIDIA_API_KEY", "").strip()
    if k:
        return k
    for p in ENV_CANDIDATES:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith("NVIDIA_API_KEY="):
                    return line.split("=", 1)[1].strip()
    return ""


def main() -> int:
    key = _key()
    if not key:
        print("NVIDIA_API_KEY not found")
        return 1
    h = {"Authorization": "Bearer " + key}
    r = requests.get("https://integrate.api.nvidia.com/v1/models", headers=h, timeout=30)
    print("models status", r.status_code)
    if r.status_code != 200:
        print(r.text[:300])
        return 1
    ids = sorted(m.get("id", "") for m in r.json().get("data", []))
    hits = [i for i in ids if any(k in i.lower() for k in
                                  ("tts", "speech", "audio", "voice", "riva", "chatterbox",
                                   "magpie", "parakeet", "whisper", "canary", "sound"))]
    print("total", len(ids), "speech-ish", len(hits))
    if "--all" in sys.argv:
        for i in ids:
            print(" ", i)
    else:
        for i in hits:
            print(" ", i)

    if "--tts" in sys.argv:
        # Probe candidate hosted TTS routes; print status codes only.
        model_ids = [
            "resembleai/chatterbox-multilingual-tts",
            "nvidia/chatterbox-multilingual-tts",
            "nvidia/magpie-tts-multilingual",
            "magpie-tts-multilingual",
        ]
        urls = [
            "https://integrate.api.nvidia.com/v1/audio/speech",
            "https://ai.api.nvidia.com/v1/audio/speech",
            "https://integrate.api.nvidia.com/v1/audio/synthesize",
        ]
        for url in urls:
            for mid in model_ids:
                try:
                    rr = requests.post(
                        url, headers={**h, "Content-Type": "application/json"},
                        json={"model": mid, "input": "Namaste, Bank Sahayak.",
                              "voice": "alloy", "response_format": "wav"},
                        timeout=20,
                    )
                    print(f"POST {url} model={mid} -> {rr.status_code} {rr.text[:120]!r}")
                except Exception as exc:  # noqa: BLE001
                    print(f"POST {url} model={mid} -> error {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
