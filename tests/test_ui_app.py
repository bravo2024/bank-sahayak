"""The Streamlit app must start and render headless with no network and no keys."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_app_renders_headless():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Bank Sahayak" in m.value for m in at.markdown)


def test_app_live_call_turn():
    at = AppTest.from_file(APP, default_timeout=30).run()
    # the chat input exists in the Live Call tab
    assert len(at.chat_input) >= 1


def test_app_has_demo_script_buttons():
    at = AppTest.from_file(APP, default_timeout=30).run()
    labels = [b.label for b in at.button]
    assert any("hello" in lbl for lbl in labels)
    assert any("customer id" in lbl for lbl in labels)


def test_demo_button_runs_a_turn_and_renders_reply(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")   # no live TTS/STT calls from tests
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")      # no keyless live TTS from tests either
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=60).run()
    hello = next(b for b in at.button if "hello" in b.label)
    hello.click().run()
    assert not at.exception, at.exception
    assert any("reached Bank Sahayak" in m.value for m in at.markdown)


def test_live_call_has_voice_controls_and_mic():
    at = AppTest.from_file(APP, default_timeout=30).run()
    labels = [t.label for t in at.toggle]
    assert any("Speak replies" in lbl for lbl in labels)
    assert any("Microphone" in lbl for lbl in labels)
    assert len(at.get("audio_input")) >= 1


def test_tabs_use_professional_names():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert [t.label for t in at.tabs] == [
        "Live Call", "Adversarial Tests", "Benchmark", "Experiments", "Scope & Limits"
    ]


def test_sidebar_lets_user_choose_brain_and_speaker():
    at = AppTest.from_file(APP, default_timeout=30).run()
    labels = [s.label for s in at.sidebar.selectbox]
    assert "Intent planner (LLM)" in labels
    assert "Speaking voice (TTS)" in labels
    brain = next(s for s in at.sidebar.selectbox if s.label == "Intent planner (LLM)")
    assert brain.options[0].startswith("Lexicon")
    speaker = next(s for s in at.sidebar.selectbox if s.label == "Speaking voice (TTS)")
    assert len(speaker.options) == 6
    assert speaker.options[0].startswith("Auto · Gnani → Edge → Google")
    assert any("Edge Neural" in o for o in speaker.options)
    assert any("Google Translate" in o for o in speaker.options)
    assert any("Gemini TTS" in o for o in speaker.options)


def test_public_demo_keeps_free_voices_and_disables_llm(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    monkeypatch.delenv("SAHAYAK_FREE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception, at.exception
    speaker = next(s for s in at.sidebar.selectbox if s.label == "Speaking voice (TTS)")
    assert len(speaker.options) == 3
    assert any("Edge Neural" in o for o in speaker.options)
    brain = next(s for s in at.sidebar.selectbox if s.label == "Intent planner (LLM)")
    assert brain.disabled is True
    assert any("Edge and Google voices synthesize live without keys" in m.value
               for m in list(at.markdown) + list(at.caption))


def test_quick_actions_and_handoff_summary(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=60).run()
    labels = [b.label for b in at.button]
    for expected in ("Repeat last reply", "Card status", "Replace card",
                     "File complaint", "Talk to a human"):
        assert any(expected in lbl for lbl in labels), expected
    human = next(b for b in at.button if "Talk to a human" in b.label)
    human.click().run()
    assert not at.exception, at.exception
    assert any("Handed off to a human agent" in m.value for m in at.markdown)
    assert any("caller_requested_human" in m.value for m in at.markdown)
    assert any("Compliance: PASS" in m.value for m in at.markdown)


def test_mid_call_language_switch_syncs_selector(monkeypatch):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.chat_input[0].set_value("hello").run()
    at.chat_input[0].set_value("customer id 55501234567 last four 4821").run()
    at.chat_input[0].set_value("speak in hindi").run()
    assert not at.exception, at.exception
    lang_sel = next(s for s in at.selectbox if s.label == "Language")
    assert lang_sel.value == "hi"
    assert any("हिंदी" in m.value for m in at.markdown)


def test_audio_plays_for_cached_reply_when_cache_present(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    if not any((root / ".cache" / "voice" / "audio").glob("tts_*.wav")):
        return  # fresh clone without the local cache: no audio expected
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")   # cached audio only, no live calls
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    at = AppTest.from_file(APP, default_timeout=60).run()
    hello = next(b for b in at.button if "hello" in b.label)
    hello.click().run()
    assert not at.exception, at.exception
    assert len(at.get("audio")) >= 1
