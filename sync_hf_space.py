"""Build a clean, self-contained Hugging Face Docker Space in ./hf_space.

HF Spaces run Streamlit through the Docker SDK (there is no native Streamlit SDK, and
ZeroGPU is Gradio-only). The staging folder contains only what app.py needs at runtime:

  app.py · ui_theme.py · gnani_client.py · bank/ · bench/{voice_providers,voice_store,readme_tables}
  artifacts/*.json · .streamlit/config.toml · requirements.txt · Dockerfile · README.md (Space card)

Usage:  python sync_hf_space.py
        hf upload <user>/bank-sahayak hf_space --repo-type space   # after hf auth login
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "hf_space"

BENCH_FILES = ("__init__.py", "voice_providers.py", "voice_store.py", "readme_tables.py")

DOCKERFILE = """FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \\
    PYTHONUNBUFFERED=1 \\
    SAHAYAK_PUBLIC_DEMO=1 \\
    SAHAYAK_FREE_TTS=1

RUN apt-get update && apt-get install -y --no-install-recommends curl \\
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8501

HEALTHCHECK CMD curl --fail http://localhost:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--browser.gatherUsageStats=false"]
"""

SPACE_README = """---
title: Bank Sahayak
emoji: 🏦
colorFrom: indigo
colorTo: green
sdk: docker
app_port: 8501
pinned: false
short_description: Voice bank assistant with deterministic safety kernel
---

# Bank Sahayak — Voice Customer Care

A digital voice customer-care assistant demonstrated on a fictional, unnamed bank.
**Bank Sahayak** (बैंक सहायक = "bank assistant") is the assistant, not a bank.

- Deterministic **authz kernel** outside the LLM: no protected data before verification,
  no state change without the caller's own unambiguous "yes", never asks for OTP/PIN/CVV.
- 12 SQL-backed tools, 185 typed scenarios (97/97 gate reach, 0 false executes), 7 languages
  (en, hi, hinglish, ta, bn, mr, te), human handoff, repeat, mid-call language switch,
  step-up verification for high-risk actions, AI/recording disclosure and audit redaction.
- **Public demo mode** (`SAHAYAK_PUBLIC_DEMO=1`, set in the Dockerfile): keyed APIs
  (Gnani, LLM, microphone) are off; free keyless Edge Neural / Google Translate TTS
  synthesize live replies with no API key, and cached clips replay offline.

Try the **Live Call** tab with the demo script on the right, or the **Adversarial Tests** tab.
Everything is synthetic: fictional customers, 11-digit IDs starting with 5, cards store only
last-4. No real bank, no real money movement, no investment advice.
"""

CONFIG_TOML = """[theme]
primaryColor = "#0F766E"
backgroundColor = "#F7F4EE"
secondaryBackgroundColor = "#FFFFFF"
textColor = "#0B1B2B"
font = "sans serif"

[server]
headless = true

[browser]
gatherUsageStats = false
"""


def build() -> Path:
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "bank").mkdir(parents=True)
    (OUT / "bench").mkdir(parents=True)
    (OUT / "artifacts").mkdir(parents=True)
    (OUT / ".streamlit").mkdir(parents=True)

    for name in ("app.py", "ui_theme.py", "gnani_client.py", "requirements.txt"):
        shutil.copy2(ROOT / name, OUT / name)
    for p in (ROOT / "bank").glob("*.py"):
        shutil.copy2(p, OUT / "bank" / p.name)
    for name in BENCH_FILES:
        shutil.copy2(ROOT / "bench" / name, OUT / "bench" / name)
    for p in (ROOT / "artifacts").glob("*.json"):
        shutil.copy2(p, OUT / "artifacts" / p.name)

    (OUT / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    (OUT / "README.md").write_text(SPACE_README, encoding="utf-8")
    (OUT / ".streamlit" / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")

    # sanity: the artifacts the app reads must be present and valid JSON
    needed = ("typed_run.json", "hostile_planner.json", "slots.json", "redteam.json",
              "safety_by_language.json", "voice_journeys.json", "voice_slots.json",
              "credit_ledger.json")
    for name in needed:
        p = OUT / "artifacts" / name
        assert p.exists(), f"missing artifact {name}"
        json.loads(p.read_text(encoding="utf-8"))
    return OUT


if __name__ == "__main__":
    out = build()
    files = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    print(f"built {out} ({len(files)} files)")
    for f in files:
        print("  ", f)
