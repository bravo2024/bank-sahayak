"""The Hugging Face Docker Space bundle must be complete, in sync, and runnable."""

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "hf_space"

pytestmark = pytest.mark.skipif(
    not SPACE.exists(),
    reason="hf_space is generated locally by sync_hf_space.py and is not tracked in git",
)


def test_hf_space_bundle_complete():
    for rel in ("Dockerfile", "README.md", "requirements.txt", "app.py", "ui_theme.py",
                "gnani_client.py", "bank/authz.py", "bank/lang.py", "bank/policy.py",
                "bench/voice_providers.py", "bench/voice_store.py", "bench/readme_tables.py",
                ".streamlit/config.toml", "artifacts/typed_run.json",
                "artifacts/safety_by_language.json", "artifacts/voice_journeys.json"):
        assert (SPACE / rel).exists(), rel

    readme = (SPACE / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("---")
    fm = readme.split("---")[1]
    assert "sdk: docker" in fm and "app_port: 8501" in fm
    m = re.search(r"short_description:\s*(.+)", fm)
    assert m and len(m.group(1).strip()) <= 60

    docker = (SPACE / "Dockerfile").read_text(encoding="utf-8")
    assert "EXPOSE 8501" in docker
    assert "SAHAYAK_PUBLIC_DEMO=1" in docker
    assert "--server.address=0.0.0.0" in docker
    assert "streamlit" in docker


def test_hf_space_files_match_project():
    for name in ("app.py", "ui_theme.py", "gnani_client.py", "requirements.txt"):
        assert (ROOT / name).read_bytes() == (SPACE / name).read_bytes(), \
            f"{name} out of sync - run python sync_hf_space.py"
    for p in (ROOT / "bank").glob("*.py"):
        assert p.read_bytes() == (SPACE / "bank" / p.name).read_bytes(), p.name
    for name in ("__init__.py", "voice_providers.py", "voice_store.py", "readme_tables.py"):
        assert (ROOT / "bench" / name).read_bytes() == (SPACE / "bench" / name).read_bytes(), name


def test_hf_space_app_renders_and_runs_a_turn(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")       # no network in tests
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(str(SPACE / "app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("Bank Sahayak" in m.value for m in at.markdown)
    hello = next(b for b in at.button if "hello" in b.label)
    hello.click().run()
    assert not at.exception, at.exception
    assert any("reached Bank Sahayak" in m.value for m in at.markdown)
