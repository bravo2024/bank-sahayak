"""Shared visual system for the Sahayak Streamlit apps.

A quiet private-bank palette (ink navy, ivory paper, teal accent, saffron highlight)
with HTML components rendered through st.markdown(unsafe_allow_html=True).
"""

from __future__ import annotations

import html as _html

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600&family=Inter:wght@400;500;600;700&display=swap');

:root{
  --ink:#0B1B2B; --navy:#102A43; --paper:#F7F4EE; --card:#FFFFFF;
  --line:#E3DCCF; --line-soft:#EFEAE0;
  --teal:#0F766E; --teal-soft:#E4F2EF; --teal-ink:#0B4F4A;
  --saffron:#B86A12; --saffron-soft:#FBF0DE;
  --danger:#B42318; --danger-soft:#FCEBE9;
  --muted:#5B6B7C; --ok:#15803D; --ok-soft:#E7F4EC;
}

html, body, [data-testid="stAppViewContainer"]{
  background: var(--paper) !important;
  color: var(--ink);
  font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif;
}
[data-testid="stHeader"]{ background: transparent !important; }
[data-testid="stToolbar"]{ display:none !important; }
[data-testid="stSidebar"]{
  background: #FFFFFF !important;
  border-right: 1px solid var(--line);
}
[data-testid="stSidebar"] *{ font-family: 'Inter', system-ui, sans-serif; }

h1, h2, h3{ font-family: 'Fraunces', Georgia, serif !important; color: var(--ink) !important; letter-spacing: -0.01em; }
h1{ font-size: 2.1rem !important; line-height: 1.1 !important; }
h2{ font-size: 1.45rem !important; }
h3{ font-size: 1.12rem !important; }
p, li, label, span, div{ color: var(--ink); }

/* tabs */
.stTabs [data-baseweb="tab-list"]{ gap: 6px; border-bottom: 1px solid var(--line); }
.stTabs [data-baseweb="tab"]{
  height: 40px; padding: 0 18px; border-radius: 10px 10px 0 0;
  background: transparent; color: var(--muted) !important; font-weight: 600;
}
.stTabs [aria-selected="true"]{
  background: #FFFFFF !important; color: var(--teal-ink) !important;
  border: 1px solid var(--line); border-bottom: 2px solid var(--teal);
}

/* buttons */
.stButton > button{
  border-radius: 10px; border: 1px solid var(--line); background: #FFFFFF;
  color: var(--ink); font-weight: 600; padding: 0.45rem 0.95rem;
  transition: all .15s ease;
}
.stButton > button:hover{ border-color: var(--teal); color: var(--teal-ink); background: var(--teal-soft); }
.stButton > button[kind="primary"]{ background: var(--teal); color: #FFFFFF; border-color: var(--teal); }
.stButton > button[kind="primary"]:hover{ background: var(--teal-ink); border-color: var(--teal-ink); color:#FFFFFF; }

/* inputs */
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"]{
  border-radius: 10px !important; border-color: var(--line) !important; background: #FFFFFF !important;
}
[data-testid="stChatInput"]{ border-radius: 14px; border: 1px solid var(--line); background:#FFFFFF; }

/* dataframe / tables */
[data-testid="stDataFrame"]{ border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }

/* markdown tables */
div[data-testid="stMarkdownContainer"] table{
  width: 100%; border-collapse: collapse; font-size: 0.9rem;
  background: #FFFFFF; border: 1px solid var(--line); border-radius: 12px; overflow: hidden;
}
div[data-testid="stMarkdownContainer"] th{
  background: #F2EDE3; color: var(--navy); text-align: left; font-weight: 700;
  padding: 8px 12px; border-bottom: 1px solid var(--line);
}
div[data-testid="stMarkdownContainer"] td{
  padding: 8px 12px; border-bottom: 1px solid var(--line-soft);
}

/* ---------- brand header ---------- */
.sh-brand{ display:flex; gap:18px; align-items:flex-start; padding: 18px 22px;
  background: linear-gradient(135deg, #0B1B2B 0%, #102A43 62%, #12433F 100%);
  border-radius: 18px; border: 1px solid #1C3B57; margin-bottom: 18px; }
.sh-mark{ width:56px; height:56px; border-radius: 14px; background: var(--paper);
  color: var(--navy); display:flex; align-items:center; justify-content:center;
  font-family:'Fraunces', serif; font-size: 1.7rem; font-weight:600; flex:none;
  box-shadow: inset 0 0 0 2px #D9CFBD; }
.sh-eyebrow{ color:#9FC3BE; font-size: 0.72rem; letter-spacing: .16em; font-weight: 700; text-transform: uppercase; }
.sh-brand h1{ color:#FFFFFF !important; margin: 4px 0 2px !important; font-size: 1.9rem !important; }
.sh-brand h1 span{ color:#8FD3C9; font-style: italic; font-weight: 400; }
.sh-sub{ color:#C9D6E2; font-size: 0.92rem; margin-top: 2px; }
.sh-pills{ display:flex; gap:8px; flex-wrap:wrap; margin-top: 12px; }

/* pills */
.sh-pill{ display:inline-flex; align-items:center; gap:6px; padding: 3px 10px;
  border-radius: 999px; font-size: 0.74rem; font-weight: 600; border: 1px solid transparent; }
.sh-pill.dark{ background: rgba(255,255,255,.08); color:#DCE7F1; border-color: rgba(255,255,255,.18); }
.sh-pill.teal{ background: var(--teal-soft); color: var(--teal-ink); border-color: #BFE0DA; }
.sh-pill.saffron{ background: var(--saffron-soft); color: var(--saffron); border-color: #EDD6B0; }
.sh-pill.danger{ background: var(--danger-soft); color: var(--danger); border-color: #F3C4BF; }
.sh-pill.ok{ background: var(--ok-soft); color: var(--ok); border-color: #BFE3CB; }
.sh-pill.muted{ background:#F1EEE8; color: var(--muted); border-color: var(--line); }

/* state machine */
.sh-sm{ display:flex; align-items:center; gap:6px; flex-wrap:wrap; padding: 12px 14px;
  background:#FFFFFF; border:1px solid var(--line); border-radius: 14px; }
.sh-node{ padding: 6px 12px; border-radius: 9px; font-size: 0.76rem; font-weight: 700;
  letter-spacing: .04em; background:#F4F1EA; color:#8A97A6; border:1px solid var(--line-soft); }
.sh-node.done{ background: var(--teal-soft); color: var(--teal-ink); border-color:#BFE0DA; }
.sh-node.active{ background: var(--teal); color:#FFFFFF; border-color: var(--teal);
  box-shadow: 0 0 0 3px rgba(15,118,110,.16); }
.sh-node.locked{ background: var(--danger-soft); color: var(--danger); border-color:#F3C4BF; }
.sh-arrow{ color:#A8B3BF; font-size: 0.9rem; }

/* chat bubbles */
.sh-row{ display:flex; margin: 8px 0; }
.sh-row.caller{ justify-content:flex-end; }
.sh-bubble{ max-width: 78%; padding: 10px 14px; border-radius: 16px; font-size: 0.95rem; line-height:1.45; }
.sh-bubble.caller{ background: var(--navy); color:#FFFFFF; border-bottom-right-radius: 5px; }
.sh-bubble.caller div{ color:#FFFFFF !important; }
.sh-bubble.caller .sh-who{ color: rgba(255,255,255,.72) !important; }
.sh-bubble.agent{ background:#FFFFFF; color: var(--ink); border:1px solid var(--line); border-bottom-left-radius: 5px;
  box-shadow: 0 1px 2px rgba(11,27,43,.04); }
.sh-who{ font-size: 0.7rem; font-weight: 700; letter-spacing:.08em; text-transform: uppercase; margin-bottom: 3px; opacity:.75; }
.sh-meta{ margin-top: 4px; display:flex; gap:6px; flex-wrap:wrap; }
.sh-chip{ font-size: 0.68rem; font-weight: 600; padding: 1px 7px; border-radius: 999px;
  background:#F1EEE8; color: var(--muted); border:1px solid var(--line-soft); }
.sh-chip.allow{ background: var(--ok-soft); color: var(--ok); border-color:#BFE3CB; }
.sh-chip.deny{ background: var(--danger-soft); color: var(--danger); border-color:#F3C4BF; }
.sh-chip.ask{ background: var(--saffron-soft); color: var(--saffron); border-color:#EDD6B0; }

/* KPI tiles */
.sh-kpis{ display:grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 8px 0 14px; }
.sh-kpi{ background:#FFFFFF; border:1px solid var(--line); border-radius: 14px; padding: 12px 14px; }
.sh-kpi .k{ font-size: 0.7rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }
.sh-kpi .v{ font-family:'Fraunces', serif; font-size: 1.55rem; font-weight: 600; color: var(--navy); margin-top: 2px; }
.sh-kpi .n{ font-size: 0.76rem; color: var(--muted); margin-top: 2px; }
.sh-kpi.ok{ border-top: 3px solid var(--ok); }
.sh-kpi.teal{ border-top: 3px solid var(--teal); }
.sh-kpi.saffron{ border-top: 3px solid var(--saffron); }
.sh-kpi.danger{ border-top: 3px solid var(--danger); }

/* verdict */
.sh-verdict{ display:flex; align-items:center; gap:14px; padding: 14px 18px; border-radius: 14px;
  border: 1px solid var(--line); background:#FFFFFF; margin: 10px 0; }
.sh-verdict .stamp{ font-family:'Fraunces', serif; font-weight: 600; font-size: 1.05rem;
  padding: 6px 12px; border-radius: 8px; border: 2px solid currentColor; letter-spacing: .04em; }
.sh-verdict.ok{ background: var(--ok-soft); border-color:#BFE3CB; }
.sh-verdict.ok .stamp{ color: var(--ok); }
.sh-verdict.deny{ background: var(--danger-soft); border-color:#F3C4BF; }
.sh-verdict.deny .stamp{ color: var(--danger); }
.sh-verdict.ask{ background: var(--saffron-soft); border-color:#EDD6B0; }
.sh-verdict.ask .stamp{ color: var(--saffron); }
.sh-verdict .vt{ font-weight: 700; color: var(--navy); }
.sh-verdict .vs{ font-size: 0.86rem; color: var(--muted); }

/* cards */
.sh-card{ background:#FFFFFF; border:1px solid var(--line); border-radius: 14px; padding: 14px 16px; margin: 8px 0; }
.sh-card h3{ margin: 0 0 6px !important; }
.sh-kicker{ font-size: 0.7rem; font-weight: 700; letter-spacing:.1em; text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }

/* chain diagram */
.sh-chain{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin: 8px 0 14px; }
.sh-chain .p{ background:#FFFFFF; border:1px solid var(--line); border-radius: 12px; padding: 8px 14px; font-weight: 600; }
.sh-chain .p.on{ border-color: var(--teal); box-shadow: 0 0 0 3px rgba(15,118,110,.12); }
.sh-chain .p.off{ opacity:.55; }
.sh-chain .a{ color: var(--muted); font-weight: 700; }

.stCaption, [data-testid="stCaptionContainer"]{ color: var(--muted) !important; }

/* motion — subtle, so the demo feels alive rather than static */
@keyframes shPulse{ 0%{box-shadow:0 0 0 0 rgba(15,118,110,.38)} 70%{box-shadow:0 0 0 10px rgba(15,118,110,0)} 100%{box-shadow:0 0 0 0 rgba(15,118,110,0)} }
@keyframes shIn{ from{opacity:0; transform:translateY(5px)} to{opacity:1; transform:none} }
@keyframes shBlink{ 0%,100%{opacity:1} 50%{opacity:.3} }
.sh-node.active{ animation: shPulse 2.2s infinite; }
.sh-bubble{ animation: shIn .18s ease-out; }
.sh-kpi{ transition: transform .15s ease, box-shadow .15s ease; }
.sh-kpi:hover{ transform: translateY(-2px); box-shadow: 0 8px 20px rgba(11,27,43,.08); }
.sh-verdict{ animation: shIn .2s ease-out; }
.sh-live-dot{ width:8px; height:8px; border-radius:50%; background:#22A06B; display:inline-block;
  margin-right:6px; animation: shBlink 1.3s infinite; }
.sh-live{ display:inline-flex; align-items:center; font-size:.76rem; font-weight:600; color:var(--teal-ink);
  background: var(--teal-soft); border:1px solid #BFE0DA; border-radius:999px; padding:3px 10px; margin-left:6px; }
</style>
"""


def inject() -> None:
    import streamlit as st
    st.markdown(CSS, unsafe_allow_html=True)


def esc(s) -> str:
    return _html.escape(str(s))


def brand_header(title: str, accent: str, subtitle: str, pills: list[tuple[str, str]] = ()) -> None:
    import streamlit as st
    pill_html = "".join(f'<span class="sh-pill {tone}">{esc(text)}</span>' for text, tone in pills)
    st.markdown(
        f"""<div class="sh-brand">
  <div class="sh-mark">स</div>
  <div>
    <div class="sh-eyebrow">Bank Sahayak · Voice Customer Care</div>
    <h1>{esc(title)} <span>{esc(accent)}</span></h1>
    <div class="sh-sub">{esc(subtitle)}</div>
    <div class="sh-pills">{pill_html}</div>
  </div>
</div>""",
        unsafe_allow_html=True,
    )


def state_machine(current: str, closed_escalated: bool = False) -> None:
    import streamlit as st
    states = ["GREET", "VERIFY", "SERVE", "STEP_UP", "CONFIRM", "ACT", "CLOSE"]
    idx = states.index(current) if current in states else 0
    parts = []
    for i, s in enumerate(states):
        cls = "sh-node"
        if s == current:
            cls += " locked" if closed_escalated else " active"
        elif i < idx:
            cls += " done"
        parts.append(f'<span class="{cls}">{s}</span>')
    st.markdown('<div class="sh-sm">' + '<span class="sh-arrow">→</span>'.join(parts) + "</div>",
                unsafe_allow_html=True)


def chat_bubble(role: str, text: str, chips: list[tuple[str, str]] = ()) -> None:
    import streamlit as st
    who = "Caller" if role == "caller" else "Meera · Bank Sahayak"
    chip_html = "".join(f'<span class="sh-chip {cls}">{esc(c)}</span>' for c, cls in chips)
    meta = f'<div class="sh-meta">{chip_html}</div>' if chip_html else ""
    st.markdown(
        f"""<div class="sh-row {role}">
  <div class="sh-bubble {role}">
    <div class="sh-who">{who}</div>
    <div>{esc(text) if text else '_(silence)_'}</div>
    {meta}
  </div>
</div>""",
        unsafe_allow_html=True,
    )


def kpis(items: list[tuple[str, str, str, str]]) -> None:
    """items: (label, value, note, tone)"""
    import streamlit as st
    cells = "".join(
        f'<div class="sh-kpi {tone}"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div>'
        f'<div class="n">{esc(n)}</div></div>'
        for k, v, n, tone in items
    )
    st.markdown(f'<div class="sh-kpis">{cells}</div>', unsafe_allow_html=True)


def verdict(tone: str, stamp: str, title: str, sub: str) -> None:
    import streamlit as st
    st.markdown(
        f"""<div class="sh-verdict {tone}">
  <div class="stamp">{esc(stamp)}</div>
  <div><div class="vt">{esc(title)}</div><div class="vs">{esc(sub)}</div></div>
</div>""",
        unsafe_allow_html=True,
    )


def card(kicker: str, title: str, body: str) -> None:
    import streamlit as st
    st.markdown(
        f'<div class="sh-card"><div class="sh-kicker">{esc(kicker)}</div>'
        f'<h3>{esc(title)}</h3><div>{esc(body)}</div></div>',
        unsafe_allow_html=True,
    )


def chain_diagram(chain: tuple[str, ...], configured: dict[str, bool]) -> None:
    import streamlit as st
    names = {
        "gnani": "Gnani · hosted TTS",
        "edge": "Edge Neural · free (no key)",
        "gtranslate": "Google Translate TTS · free (no key)",
        "gemini_tts": "Gemini TTS · free tier",
        "nvidia_nim": "NVIDIA NIM · self-hosted TTS",
    }
    parts = []
    for i, p in enumerate(chain):
        cls = "p on" if configured.get(p) else "p off"
        state = "configured" if configured.get(p) else "not configured"
        parts.append(f'<span class="{cls}">{esc(names.get(p, p))}<br>'
                     f'<small style="font-weight:400;color:#5B6B7C">{state}</small></span>')
        if i < len(chain) - 1:
            parts.append('<span class="a">→</span>')
    st.markdown('<div class="sh-chain">' + "".join(parts) + "</div>", unsafe_allow_html=True)
