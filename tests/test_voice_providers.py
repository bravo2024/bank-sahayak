"""Provider-chain fallback tests: no live network, injected HTTP and Gnani fakes."""

import base64
import io
import json
import wave

import pytest

from bench import voice_providers as vp


def _wav(seconds: float = 0.2, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


class Resp:
    def __init__(self, status=200, content=b"", headers=None, obj=None):
        self.status_code = status
        self.content = content
        self.headers = headers or {"content-type": "audio/wav"}
        self._obj = obj
        self.text = content.decode("utf-8", errors="replace") if content else ""

    def json(self):
        if self._obj is not None:
            return self._obj
        return json.loads(self.content.decode("utf-8"))


@pytest.fixture()
def nim_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(vp, "NIM_CACHE", tmp_path / "nim")
    return vp.NvidiaNimConfig(base_url="http://localhost:9000", mode="riva",
                              model="resembleai/chatterbox-multilingual-tts", voice="Mia")


def test_gnani_first_when_available(nim_cfg):
    calls = []

    def gnani(text, lang):
        calls.append(text)
        return vp.TTSResult(_wav(), "gnani", "timbre-v3.0", lang, 0.5, True, 0.2)

    def post(*a, **k):
        raise AssertionError("NIM must not be called when Gnani succeeds")

    res = vp.synthesize("hello", "en", ("gnani", "nvidia_nim"), nim_cfg, nim_post=post, gnani_fn=gnani)
    assert res.provider == "gnani" and calls == ["hello"]
    assert [a["provider"] for a in res.attempts] == ["gnani"]
    assert res.attempts[0]["ok"] is True


def test_fallback_to_nim_when_gnani_fails(nim_cfg):
    seen = {}

    def gnani(text, lang):
        raise vp.ProviderUnavailable("gnani: BudgetExceeded")

    def post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["body"] = json
        return Resp(200, _wav())

    res = vp.synthesize("namaste", "hi", ("gnani", "nvidia_nim"), nim_cfg, nim_post=post, gnani_fn=gnani)
    assert res.provider == "nvidia_nim"
    assert [a["provider"] for a in res.attempts] == ["gnani", "nvidia_nim"]
    assert res.attempts[0]["ok"] is False and "BudgetExceeded" in res.attempts[0]["error"]
    assert res.attempts[1]["ok"] is True
    assert seen["url"] == "http://localhost:9000/v1/audio/synthesize"
    assert seen["body"]["language_code"] == "hi-IN"
    assert seen["body"]["text"] == "namaste"
    assert seen["body"]["voice_name"] == "Mia"
    assert seen["body"]["encoding"] == "LINEAR_PCM"
    assert res.duration_s > 0


def test_openai_mode_body(nim_cfg):
    cfg = vp.NvidiaNimConfig(base_url="http://localhost:8000/", mode="openai", voice="alloy")
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen["url"], seen["body"] = url, json
        return Resp(200, _wav())

    res = vp.synthesize("hi", "en", ("nvidia_nim",), cfg, nim_post=post,
                        gnani_fn=lambda *a: (_ for _ in ()).throw(AssertionError()))
    assert res.provider == "nvidia_nim"
    assert seen["url"] == "http://localhost:8000/v1/audio/speech"
    assert seen["body"] == {"model": "resembleai/chatterbox-multilingual-tts", "input": "hi",
                            "voice": "alloy", "response_format": "wav"}


def test_all_providers_failed_lists_attempts(nim_cfg):
    def gnani(text, lang):
        raise vp.ProviderUnavailable("gnani: down")

    cfg = vp.NvidiaNimConfig()  # no base url
    with pytest.raises(vp.AllProvidersFailed) as ei:
        vp.synthesize("hello", "en", ("gnani", "nvidia_nim"), cfg, nim_post=None, gnani_fn=gnani)
    attempts = ei.value.attempts
    assert [a["provider"] for a in attempts] == ["gnani", "nvidia_nim"]
    assert all(not a["ok"] for a in attempts)
    assert "base URL not set" in attempts[1]["error"]


def test_nim_http_error_is_unavailable(nim_cfg):
    def post(url, json=None, headers=None, timeout=None):
        return Resp(500, b"internal error")

    with pytest.raises(vp.ProviderUnavailable) as ei:
        vp.nim_tts("hello", "en", nim_cfg, post=post)
    assert "NIM HTTP 500" in str(ei.value)


def test_nim_base64_json_response(nim_cfg):
    payload = {"audio": base64.b64encode(_wav()).decode("ascii")}
    raw = json.dumps(payload).encode("utf-8")

    def post(url, json=None, headers=None, timeout=None):
        return Resp(200, raw, headers={"content-type": "application/json"}, obj=payload)

    res = vp.nim_tts("hello", "en", nim_cfg, post=post)
    assert res.ok and res.provider == "nvidia_nim"


def test_nim_cached_second_call_does_not_hit_network(nim_cfg):
    n = {"calls": 0}

    def post(url, json=None, headers=None, timeout=None):
        n["calls"] += 1
        return Resp(200, _wav())

    r1 = vp.nim_tts("cache me", "en", nim_cfg, post=post)
    r2 = vp.nim_tts("cache me", "en", nim_cfg, post=post)
    assert n["calls"] == 1 and r1.cached is False and r2.cached is True
    assert r1.audio == r2.audio


def test_nim_api_key_sent_as_bearer(nim_cfg):
    seen = {}
    cfg = vp.NvidiaNimConfig(base_url="http://localhost:9000", api_key="secret-nim-key")

    def post(url, json=None, headers=None, timeout=None):
        seen["auth"] = headers.get("Authorization")
        return Resp(200, _wav())

    vp.nim_tts("hello", "en", cfg, post=post)
    assert seen["auth"] == "Bearer secret-nim-key"


def test_chain_status_shape():
    st = vp.chain_status(vp.NvidiaNimConfig())
    assert set(st) == {"gnani", "edge", "gtranslate", "gemini_tts", "gemini_stt", "nvidia_nim"}
    assert "configured" in st["gnani"] and "remaining_est" in st["gnani"]
    assert st["nvidia_nim"]["configured"] is False
    assert st["edge"]["keyless"] is True and st["gtranslate"]["keyless"] is True
    assert "configured" in st["gemini_tts"] and "configured" in st["gemini_stt"]


def test_public_mode_blocks_live_tts_by_default(monkeypatch):
    monkeypatch.delenv("SAHAYAK_PUBLIC_DEMO", raising=False)
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    assert vp.public_mode() is False
    assert vp.live_tts_allowed() is True

    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    assert vp.public_mode() is True
    assert vp.live_tts_allowed() is False

    monkeypatch.setenv("SAHAYAK_LIVE_TTS", "1")
    assert vp.live_tts_allowed() is True


# --------------------------------------------------------------------------- #
# Free hosted providers: Edge Neural (edge-tts) and Google Translate TTS
# --------------------------------------------------------------------------- #

@pytest.fixture()
def free_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(vp, "FREE_CACHE", tmp_path / "free")
    monkeypatch.delenv("SAHAYAK_FREE_TTS", raising=False)
    return tmp_path / "free"


def test_default_chain_is_gnani_then_free_fallbacks():
    assert vp.DEFAULT_CHAIN == ("gnani", "edge", "gtranslate")
    assert vp.KEYLESS_PROVIDERS == ("edge", "gtranslate")


def test_fallback_to_edge_when_gnani_fails(free_cache):
    seen = {}

    def gnani(text, lang):
        raise vp.ProviderUnavailable("gnani: BudgetExceeded")

    def edge(text, lang, allow_live=True):
        seen["lang"], seen["allow_live"] = lang, allow_live
        return vp.TTSResult(_wav(), "edge", "edge-neural", lang, 0.4, False, 0.2)

    res = vp.synthesize("namaste", "hi", ("gnani", "edge"), gnani_fn=gnani, edge_fn=edge)
    assert res.provider == "edge" and res.ok
    assert [a["provider"] for a in res.attempts] == ["gnani", "edge"]
    assert res.attempts[0]["ok"] is False and res.attempts[1]["ok"] is True
    assert seen == {"lang": "hi", "allow_live": True}


def test_edge_provider_uses_language_voice_and_caches(free_cache, monkeypatch):
    calls = []

    def fake_mp3(text, voice, rate):
        calls.append((text, voice, rate))
        return b"\xff\xf3" + b"\x00" * 64

    monkeypatch.setattr(vp, "_edge_mp3", fake_mp3)
    monkeypatch.setattr(vp, "_mp3_to_wav", lambda mp3: _wav())

    r1 = vp.edge_tts("नमस्ते", "hi")
    r2 = vp.edge_tts("नमस्ते", "hi")
    assert r1.provider == "edge" and r1.ok and r1.duration_s > 0
    assert r2.cached is True and len(calls) == 1
    assert calls[0][1] == "hi-IN-SwaraNeural"

    vp.edge_tts("vanakkam", "ta")
    assert calls[-1][1] == "ta-IN-PallaviNeural"
    vp.edge_tts("haan ji", "hinglish")
    assert calls[-1][1] == "hi-IN-SwaraNeural"
    vp.edge_tts("hello", "en")
    assert calls[-1][1] == "en-IN-NeerjaNeural"


def test_edge_offline_miss_raises_without_network(free_cache, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network must not be touched when live is off")

    monkeypatch.setattr(vp, "_edge_mp3", boom)
    with pytest.raises(vp.ProviderUnavailable) as ei:
        vp.edge_tts("uncached line", "en", allow_live=False)
    assert "live calls disabled" in str(ei.value)


def test_gtranslate_splits_long_text_and_caches(free_cache, monkeypatch):
    seen = []

    def fake_get(text, tl):
        seen.append((text, tl))
        return b"\xff\xf3" + b"\x00" * 400

    monkeypatch.setattr(vp, "_gt_mp3", fake_get)
    monkeypatch.setattr(vp, "_mp3_to_wav", lambda mp3: _wav())

    long_text = " ".join(["Please check my account balance and tell me the last three transactions."] * 4)
    r1 = vp.gtranslate_tts(long_text, "hi")
    n_after_first = len(seen)
    r2 = vp.gtranslate_tts(long_text, "hi")
    assert r1.provider == "gtranslate" and r1.ok and r2.cached is True
    assert n_after_first > 1 and all(len(t) <= 180 for t, _ in seen)
    assert all(tl == "hi" for _, tl in seen)
    assert len(seen) == n_after_first          # cached replay made no new calls
    vp.gtranslate_tts("hello", "en")
    assert seen[-1] == ("hello", "en") and len(seen) == n_after_first + 1


def test_gemini_tts_wraps_pcm_and_hides_key(free_cache, monkeypatch):
    monkeypatch.setattr(vp, "_gemini_key", lambda: "fake-gemini-key-not-real")
    pcm = b"\x01\x00" * 2400  # 0.1 s at 24 kHz, 16-bit mono
    payload = {"candidates": [{"content": {"parts": [{"inlineData": {
        "mimeType": "audio/L16;codec=pcm;rate=24000",
        "data": base64.b64encode(pcm).decode("ascii"),
    }}]}}]}
    seen = {}

    def post(url, params=None, json=None, timeout=None):
        seen["url"], seen["params"], seen["json"] = url, params, json
        return Resp(200, b"{}", headers={"content-type": "application/json"}, obj=payload)

    res = vp.gemini_tts("hello", "en", post=post)
    assert res.provider == "gemini_tts" and res.ok
    assert "gemini-2.5-flash-preview-tts" in seen["url"]
    assert seen["params"]["key"] == "fake-gemini-key-not-real"
    assert seen["json"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert res.duration_s > 0
    for f in free_cache.glob("*.json"):
        assert "fake-gemini-key-not-real" not in f.read_text(encoding="utf-8")
    assert "fake-gemini-key-not-real" not in json.dumps(res.attempts)


def test_public_demo_keeps_keyless_live_but_blocks_keyed(monkeypatch, free_cache):
    monkeypatch.setenv("SAHAYAK_PUBLIC_DEMO", "1")
    monkeypatch.delenv("SAHAYAK_LIVE_TTS", raising=False)
    seen = {}

    def gnani(text, lang):
        raise vp.ProviderUnavailable("gnani: CacheMiss: offline")

    def edge(text, lang, allow_live=True):
        seen["edge_live"] = allow_live
        if not allow_live:
            raise vp.ProviderUnavailable("edge: live calls disabled (cache miss)")
        return vp.TTSResult(_wav(), "edge", "edge-neural", lang, 0.3, False, 0.2)

    res = vp.synthesize("hi", "en", ("gnani", "edge"), gnani_fn=gnani, edge_fn=edge,
                        allow_live=vp.live_tts_allowed())
    assert res.provider == "edge" and seen["edge_live"] is True

    # SAHAYAK_FREE_TTS=0 turns the keyless providers offline too
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    assert vp.free_tts_allowed() is False
    with pytest.raises(vp.AllProvidersFailed) as ei:
        vp.synthesize("hi", "en", ("gnani", "edge"), gnani_fn=gnani, edge_fn=edge,
                      allow_live=vp.live_tts_allowed())
    assert "live calls disabled" in ei.value.attempts[1]["error"]


def test_free_tts_allowed_defaults_on(monkeypatch):
    monkeypatch.delenv("SAHAYAK_FREE_TTS", raising=False)
    assert vp.free_tts_allowed() is True
    monkeypatch.setenv("SAHAYAK_FREE_TTS", "0")
    assert vp.free_tts_allowed() is False


# --------------------------------------------------------------------------- #
# STT chain: Gnani Prisma first, Gemini fallback
# --------------------------------------------------------------------------- #

def test_transcribe_falls_back_to_gemini_when_gnani_fails(free_cache, monkeypatch):
    monkeypatch.setattr(vp, "_gemini_key", lambda: "fake-gemini-key-not-real")
    wav = _wav()
    payload = {"candidates": [{"content": {"parts": [{"text": "मेरा बैलेंस कितना है?"}]}}]}

    def post(url, params=None, json=None, timeout=None):
        assert "generateContent" in url and params["key"] == "fake-gemini-key-not-real"
        assert json["contents"][0]["parts"][0]["inlineData"]["mimeType"] == "audio/wav"
        return Resp(200, b"{}", headers={"content-type": "application/json"}, obj=payload)

    def gnani(audio, lang):
        raise vp.ProviderUnavailable("gnani_stt: BudgetExceeded")

    res = vp.transcribe(wav, "indic-auto", gnani_fn=gnani, gemini_fn=lambda a, l, allow_live=True:
                        vp.gemini_stt(a, l, post=post, allow_live=allow_live))
    assert res.provider == "gemini_stt" and res.text == "मेरा बैलेंस कितना है?"
    assert [a["provider"] for a in res.attempts] == ["gnani", "gemini_stt"]
    assert res.attempts[0]["ok"] is False and res.attempts[1]["ok"] is True
    # second call is served from the STT cache without touching the network
    calls = {"n": 0}

    def post2(*a, **k):
        calls["n"] += 1
        return post(*a, **k)

    again = vp.gemini_stt(wav, "indic-auto", post=post2)
    assert again.cached is True and calls["n"] == 0
    for f in free_cache.glob("stt_*.json"):
        assert "fake-gemini-key-not-real" not in f.read_text(encoding="utf-8")


def test_transcribe_uses_gnani_first(free_cache):
    def gnani(audio, lang):
        return vp.STTResult("mera balance", "gnani", "prisma-v3.0", lang, 0.4, False)

    def gemini(*a, **k):
        raise AssertionError("gemini must not be called when gnani succeeds")

    res = vp.transcribe(_wav(), "indic-auto", gnani_fn=gnani, gemini_fn=gemini)
    assert res.provider == "gnani" and res.text == "mera balance"
    assert [a["provider"] for a in res.attempts] == ["gnani"]


def test_transcribe_all_failed_lists_attempts(free_cache, monkeypatch):
    monkeypatch.setattr(vp, "_gemini_key", lambda: "")

    def gnani(audio, lang):
        raise vp.ProviderUnavailable("gnani_stt: CallFailed")

    with pytest.raises(vp.AllProvidersFailed) as ei:
        vp.transcribe(_wav(), "indic-auto", gnani_fn=gnani)
    assert [a["provider"] for a in ei.value.attempts] == ["gnani", "gemini_stt"]
    assert "GEMINI_API_KEY not set" in ei.value.attempts[1]["error"]
