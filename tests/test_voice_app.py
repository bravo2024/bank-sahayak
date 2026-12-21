"""voice_app.py must render headless and fail safe when no provider is configured."""

import io
import wave
from pathlib import Path

from streamlit.testing.v1 import AppTest

from bench import voice_providers as vp

APP = str(Path(__file__).resolve().parents[1] / "voice_app.py")


def _wav(seconds: float = 0.2, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


def test_voice_app_renders():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Bank Sahayak Voice" in m.value for m in at.markdown)
    assert any("Edge Neural" in m.value for m in at.markdown)


def test_voice_app_public_mode_disables_live_synthesis(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Live synthesis is disabled" in m.value for m in list(at.markdown) + list(at.info))
    assert at.button[0].disabled is True


def test_voice_app_public_mode_allows_free_edge_synthesis(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    monkeypatch.delenv("SAHAYAK_FREE_TTS", raising=False)
    calls = []

    def fake_edge(text, language, allow_live=True):
        calls.append((text, language, allow_live))
        return vp.TTSResult(_wav(), "edge", "edge-neural", language, 0.2, False, 0.2)

    monkeypatch.setattr(vp, "edge_tts", fake_edge)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception, at.exception
    at.sidebar.radio[0].set_value("Edge Neural only (free, no key)").run()
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert calls and calls[0][2] is True
    assert any("Served by edge" in m.value for m in at.markdown)


def test_voice_app_nim_only_without_url_reports_failure():
    at = AppTest.from_file(APP, default_timeout=30).run()
    # choose NIM only and synthesize: no URL is configured, so no network is touched
    at.sidebar.radio[0].set_value("NVIDIA NIM only").run()
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert any("All providers failed" in m.value for m in at.markdown)
