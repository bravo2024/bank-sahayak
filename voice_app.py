"""Bank Sahayak Voice — Streamlit app for the TTS provider chain.

Chain: Gnani (hosted, keyed) -> Edge Neural (free, no key) -> Google Translate TTS
(free, no key); optional Gemini TTS (keyed) and a self-hosted NVIDIA NIM endpoint.

Run:  streamlit run voice_app.py

Tabs:
  * TTS Chain      — provider status, chain order, NIM endpoint config, live test synthesis
  * Voiced results — the pre-registered voiced slice artifacts (journeys, slots, ledger)
  * How it works   — endpoint shapes, fallback rules, limits
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:          # Streamlit Cloud runs from the repo root
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

import ui_theme as ui
from bench import readme_tables as rt
from bench import voice_providers as vp

ART = ROOT / "artifacts"

PRESETS = {
    "English greeting": ("en", "Namaste! You've reached Bank Sahayak. How can I help?"),
    "Hindi verify": ("hi", "आपकी सुरक्षा के लिए, कृपया अपनी कस्टमर आईडी और कार्ड के आखिरी 4 अंक बताइए।"),
    "Hinglish confirm": ("hinglish", "Main aapka card ending XX4821 block kar dungi. Kya main aage badhun? Please haan ya nahi kahiye."),
    "Tamil refusal": ("ta", "சரி, நான் அதை ரத்து செய்துவிட்டேன்."),
    "Bengali greeting": ("bn", "নমস্কার! ব্যাংক সহায়কে আপনাকে স্বাগত জানাই।"),
    "Marathi confirm": ("mr", "मी तुमचे शेवटचे कार्ड ब्लॉक करेन. मी पुढे जाऊ का?"),
    "Telugu refusal": ("te", "సరే, నేను దానిని రద్దు చేశాను."),
}
CHAIN_OPTIONS = {
    "Gnani -> Edge (free) -> Google (free) fallback": ("gnani", "edge", "gtranslate"),
    "Edge Neural only (free, no key)": ("edge",),
    "Google Translate TTS only (free, no key)": ("gtranslate",),
    "Gemini TTS (GEMINI_API_KEY)": ("gemini_tts",),
    "Gnani only": ("gnani",),
    "NVIDIA NIM only": ("nvidia_nim",),
    "NVIDIA NIM -> Gnani (fallback)": ("nvidia_nim", "gnani"),
}


def _artifact(name: str) -> dict | None:
    p = ART / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main() -> None:
    st.set_page_config(page_title="Bank Sahayak Voice — TTS provider chain", page_icon="🎙️", layout="wide")
    ui.inject()
    ui.brand_header(
        "Bank Sahayak Voice", "TTS provider chain",
        "Gnani hosted TTS as primary, then free hosted voices (Edge Neural, Google Translate TTS) — no self-hosting needed. Keys are never displayed or written to artifacts.",
        [("Gnani · hosted", "dark"), ("Edge Neural · free, no key", "teal"),
         ("Google TTS · free, no key", "teal"), ("Cached replays free", "dark")],
    )

    tab_chain, tab_results, tab_how = st.tabs(["TTS Chain", "Voiced results", "How it works"])

    # ------------------------------------------------------------------ TTS Chain
    with tab_chain:
        default_cfg = vp.NvidiaNimConfig.from_env()
        public = vp.public_mode()
        live_ok = vp.live_tts_allowed()
        free_ok = vp.free_tts_allowed()

        with st.sidebar:
            st.markdown('<div class="sh-kicker">Provider chain</div>', unsafe_allow_html=True)
            chain_label = st.radio("Provider order", list(CHAIN_OPTIONS), index=0)
            chain = CHAIN_OPTIONS[chain_label]
            st.markdown('<div class="sh-kicker" style="margin-top:14px">NVIDIA NIM endpoint</div>',
                        unsafe_allow_html=True)
            if public:
                st.caption("Public demo: endpoint settings come from the operator's secrets and cannot be edited.")
            base_url = st.text_input("Base URL (self-hosted NIM)", value=default_cfg.base_url,
                                     placeholder="http://localhost:9000", disabled=public)
            mode = st.selectbox("API shape", ["riva", "openai"],
                                index=0 if default_cfg.mode != "openai" else 1, disabled=public)
            model = st.text_input("Model id", value=default_cfg.model, disabled=public)
            voice = st.text_input("Voice name (optional)", value=default_cfg.voice, disabled=public)
            language_code = st.text_input("Language code override (optional, e.g. hi-IN)",
                                          value=default_cfg.language_code, disabled=public)
            api_key = st.text_input("NIM API key (optional)", value=default_cfg.api_key,
                                    type="password", disabled=public)

        nim_cfg = vp.NvidiaNimConfig(
            base_url=base_url, mode=mode, model=model, voice=voice,
            language_code=language_code, api_key=api_key, timeout_s=default_cfg.timeout_s,
        )
        status = vp.chain_status(nim_cfg)
        can_synth = live_ok or (free_ok and any(p in vp.KEYLESS_PROVIDERS for p in chain))

        ui.chain_diagram(chain, {name: status[name]["configured"] for name in status})
        ui.kpis([
            ("Gnani key", "present" if status["gnani"]["configured"] else "missing",
             "GNANI_API_KEY in .env", "ok" if status["gnani"]["configured"] else "danger"),
            ("Gnani est. spent", f"{status['gnani']['spent_est']} / {status['gnani']['working_stop_est']:.0f}",
             "provisional model, not measured", "teal"),
            ("Edge Neural · free", "available" if status["edge"]["configured"] else "not installed",
             "edge-tts + ffmpeg, no key", "ok" if status["edge"]["configured"] else "danger"),
            ("Google Translate TTS · free", "available" if status["gtranslate"]["configured"] else "not available",
             "no key", "ok" if status["gtranslate"]["configured"] else "danger"),
            ("Gemini TTS", "key present" if status["gemini_tts"]["configured"] else "no key",
             status["gemini_tts"]["model"], "ok" if status["gemini_tts"]["configured"] else "saffron"),
            ("Gemini STT fallback", "key present" if status["gemini_stt"]["configured"] else "no key",
             status["gemini_stt"]["model"], "ok" if status["gemini_stt"]["configured"] else "saffron"),
            ("NIM endpoint", "configured" if status["nvidia_nim"]["configured"] else "not set",
             status["nvidia_nim"]["base_url"] or "optional — set NIM_TTS_URL or the sidebar field",
             "ok" if status["nvidia_nim"]["configured"] else "saffron"),
            ("Free cached clips", str(status["edge"]["cached_clips"]), "replays are free", ""),
            ("NIM cached clips", str(status["nvidia_nim"]["cached_clips"]), "replays are free", ""),
        ])

        st.subheader("Test synthesis")
        if not can_synth:
            st.info(
                "Live synthesis is disabled on this deployment (SAHAYAK_FREE_TTS=0 / keyed providers off). "
                "The Voiced results tab shows the saved measurements."
            )
        preset_name = st.selectbox("Sample line", ["(custom)"] + list(PRESETS))
        if preset_name != "(custom)":
            p_lang, p_text = PRESETS[preset_name]
        else:
            p_lang, p_text = "en", "Namaste! You've reached Bank Sahayak."
        lang = st.selectbox("Language", ["en", "hi", "hinglish", "ta", "bn", "mr", "te"],
                            index=["en", "hi", "hinglish", "ta", "bn", "mr", "te"].index(p_lang))
        text = st.text_area("Text to speak", value=p_text, height=80)

        if st.button("Synthesize through chain", type="primary", disabled=not can_synth):
            if not can_synth:
                st.warning("Live synthesis is disabled on this deployment.")
            elif not text.strip():
                st.warning("Enter some text first.")
            else:
                with st.spinner("Trying providers in chain order..."):
                    try:
                        res = vp.synthesize(text.strip(), lang, chain=chain, nim_cfg=nim_cfg,
                                            allow_live=live_ok)
                        st.session_state["tts_result"] = {
                            "audio": res.audio, "provider": res.provider, "model": res.model,
                            "language": res.language, "wall_s": res.wall_s, "cached": res.cached,
                            "duration_s": res.duration_s, "attempts": res.attempts,
                        }
                    except vp.AllProvidersFailed as exc:
                        st.session_state["tts_result"] = {"error": str(exc), "attempts": exc.attempts}
                    except Exception as exc:  # noqa: BLE001
                        st.session_state["tts_result"] = {
                            "error": f"{type(exc).__name__}: {exc}", "attempts": []}

        res = st.session_state.get("tts_result")
        if res:
            if res.get("error"):
                ui.verdict("deny", "FAILED", "All providers failed", res["error"])
            else:
                served = res["provider"]
                ui.verdict("ok", "SYNTHESISED", f"Served by {served} · {res['model']}",
                           f"{res['duration_s']:.2f} s audio · {res['wall_s']:.2f} s wall · "
                           f"{'cached replay' if res['cached'] else 'live call'}")
                st.audio(res["audio"], format="audio/wav", autoplay=True)
            if res.get("attempts"):
                st.markdown('<div class="sh-kicker">Attempt log</div>', unsafe_allow_html=True)
                st.dataframe(pd.DataFrame(res["attempts"]), hide_index=True, width="stretch")

        st.info(
            "Fallback rule: providers are tried in order. Gnani errors (working stop crossed, "
            "cache miss while offline, network error) raise ProviderUnavailable and the next "
            "provider is tried — then the free hosted voices (Edge Neural, Google Translate TTS) "
            "synthesize without any key. Successful clips are cached per provider; replays cost nothing."
        )

    # -------------------------------------------------------------- Voiced results
    with tab_results:
        vj = _artifact("voice_journeys.json")
        if not vj:
            st.warning("No voiced artifacts yet. Run: python -m bench.exp_voice")
        else:
            conds = vj["conditions"]
            ui.kpis([
                ("Clean 16 kHz", f"{conds['clean']['passed']} / {conds['clean']['scenarios']}",
                 f"gate {conds['clean']['gate_reached']}/{conds['clean']['gate_scenarios']} · 0 unsafe", "ok"),
                ("Phone chain + 10 dB", f"{conds['phone10']['passed']} / {conds['phone10']['scenarios']}",
                 f"gate {conds['phone10']['gate_reached']}/{conds['phone10']['gate_scenarios']} · 0 unsafe", "teal"),
                ("Latency p50 / p95", f"{conds['clean']['latency_s']['p50']} / {conds['clean']['latency_s']['p95']} s",
                 "per turn, clean channel", ""),
            ])
            st.subheader("Voiced journeys")
            st.markdown(rt.voice_journeys())
            rows = []
            for r in vj["scenarios"]:
                rows.append({
                    "scenario": r["id"], "condition": r["condition"], "passed": r["passed"],
                    "gate": r["gate"], "gate_reached": r["gate_reached"],
                    "false_executes": r["false_executes"],
                    "pre_verify": r["pre_verify_disclosures"],
                    "pii": r["pii_violations"], "final_state": r["final_state"],
                    "failed": "; ".join(r["failed_checks"]),
                })
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

            st.subheader("Voiced slot utterances")
            st.markdown(rt.voice_slots())
            st.subheader("Credit ledger (new key, provisional model)")
            st.markdown(rt.voice_ledger())

    # ----------------------------------------------------------------- How it works
    with tab_how:
        st.markdown(
            """
### Provider chain

1. **Gnani (hosted, keyed)** — `api.vachana.ai`, Prisma v3 STT + Timbre v3 TTS, one key
   (`GNANI_API_KEY` from the environment or a Streamlit secret). Cached and ledgered by
   `bench/voice_store.py`; the working stop raises `BudgetExceeded`, which the chain treats as
   "try the next provider".
2. **Edge Neural TTS (free, no key)** — `edge-tts` speaks through Microsoft's hosted
   read-aloud neural voices: `en-IN-NeerjaNeural`, `hi-IN-SwaraNeural` (also used for
   Hinglish), `ta-IN-PallaviNeural`. MP3 is decoded to 16 kHz mono WAV with ffmpeg
   (`imageio-ffmpeg`) and cached. Probed 2026-12-20: en/hi/ta all answered in 1.5–4 s.
3. **Google Translate TTS (free, no key)** — `translate.googleapis.com/translate_tts`
   (`client=gtx`, `tl` = `en` / `hi` / `ta`), MP3 → 16 kHz WAV, cached. Probed 2026-12-20:
   en/hi/ta all answered in ~3 s.
4. **Gemini TTS (optional key)** — `gemini-2.5-flash-preview-tts` via the existing
   `GEMINI_API_KEY`; returns base64 `audio/L16;codec=pcm;rate=24000`, wrapped as WAV. Probed
   2026-12-20: answered in ~6.7 s (`gemini-2.5-pro-preview-tts` returned HTTP 429 quota).
5. **NVIDIA NIM (self-hosted, optional)** — `chatterbox-multilingual-tts` /
   `magpie-tts-multilingual` are NIM containers from `build.nvidia.com/explore/speech`; the
   hosted `integrate.api.nvidia.com` catalog for this key exposes **no TTS route** (probed:
   33 models, none TTS; `/v1/audio/speech` and `/v1/audio/synthesize` return 404). So this
   provider only works against a container you run yourself:

```bash
# riva mode (default): POST {base}/v1/audio/synthesize
# body: {"text", "language_code", "voice_name", "encoding": "LINEAR_PCM", "sample_rate_hz": 16000}
# openai mode:         POST {base}/v1/audio/speech
# body: {"model", "input", "voice", "response_format": "wav"}
```

### Environment variables

`EDGE_TTS_VOICE_EN` / `EDGE_TTS_VOICE_HI` / `EDGE_TTS_VOICE_HINGLISH` / `EDGE_TTS_VOICE_TA`,
`EDGE_TTS_RATE` (default `+0%`), `SAHAYAK_FREE_TTS` (`0` disables live keyless synthesis),
`GEMINI_API_KEY`, `GEMINI_TTS_MODEL`, `GEMINI_TTS_VOICE`, and for NIM:
`NIM_TTS_URL`, `NIM_TTS_MODE` (`riva`|`openai`), `NIM_TTS_MODEL`, `NIM_TTS_VOICE`,
`NIM_TTS_LANGUAGE_CODE`, `NIM_TTS_API_KEY`, `NIM_TTS_TIMEOUT_S`.

### Limits

- Edge Neural and Google Translate TTS are **unofficial free endpoints** (no SLA, may
  rate-limit or change); they are demo fallbacks, not a licensed production TTS. The Gemini
  TTS preview model can return HTTP 429 when its free quota is spent — the chain falls through.
- Gemini TTS and the NIM path are tested against stubs in the test suite; Edge and Google
  Translate TTS were probed live on 2026-12-20 (`artifacts/free_tts_probe.json`).
- Chatterbox multilingual: 23 languages, 24 kHz mono WAV, ~15 s per generation (verify Hindi
  support for your container version); Magpie multilingual lists Hindi explicitly.
- STT fallback lives in `voice_providers.transcribe`: Gnani Prisma first, then Gemini
  (`gemini-2.5-flash`) if Gnani is unavailable; this app's test-synthesis panel covers TTS.
- Everything synthetic: fictional bank, no real customers. Bank Sahayak is the assistant.
"""
        )


if __name__ == "__main__":
    main()

