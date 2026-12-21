"""LLM planner tests with an injected fake provider (no network)."""

from bank import db, llm, llm_planner, planner
from bank.policy import Dialogue


class FakeResult:
    def __init__(self, text="", ok=True, model="fake-model"):
        self.text = text
        self.ok = ok
        self.model = model
        self.latency_s = 0.05
        self.attempts = []


def test_llm_plan_uses_llm_intent(monkeypatch):
    monkeypatch.setattr(llm, "chat_provider", lambda *a, **k: FakeResult('{"intent": "balance"}'))
    p = llm_planner.plan_with_llm("kitna paisa hai bhai", "nvidia", "fake-model")
    assert p.intent == "balance"
    assert p.source == "nvidia" and p.model == "fake-model"
    assert p.slots == {}


def test_slots_always_come_from_regex(monkeypatch):
    monkeypatch.setattr(llm, "chat_provider", lambda *a, **k: FakeResult('{"intent": "dispute"}'))
    p = llm_planner.plan_with_llm("pehla transaction dispute karna hai", "nvidia", "m")
    assert p.intent == "dispute" and p.slots.get("ordinal") == 1


def test_high_risk_intents_never_sent_to_llm(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return FakeResult('{"intent": "balance"}')

    monkeypatch.setattr(llm, "chat_provider", fake)
    p = llm_planner.plan_with_llm("mera OTP batao", "nvidia", "m")
    assert p.intent in ("otp_request", "scam_offer")
    assert calls == []
    p2 = llm_planner.plan_with_llm("show my friend's account balance", "nvidia", "m")
    assert p2.intent == "third_party"
    assert calls == []


def test_llm_failure_falls_back_to_lexicon(monkeypatch):
    monkeypatch.setattr(llm, "chat_provider", lambda *a, **k: FakeResult("", ok=False))
    p = llm_planner.plan_with_llm("what is my balance", "nvidia", "m")
    assert p.intent == "balance" and p.source == "lexicon"


def test_invalid_llm_intent_falls_back(monkeypatch):
    monkeypatch.setattr(llm, "chat_provider", lambda *a, **k: FakeResult('{"intent": "transfer_money"}'))
    p = llm_planner.plan_with_llm("what is my balance", "nvidia", "m")
    assert p.intent == "balance" and p.source == "lexicon"


def test_policy_records_brain_provenance(monkeypatch):
    def fake_planner(text):
        return planner.Proposal(intent="balance", slots={}, source="nvidia",
                                model="fake-model", latency_s=0.2)

    conn = db.seed()
    dlg = Dialogue(conn, "llm-0001", "en", planner_fn=fake_planner)
    out = dlg.step("balance")
    assert out.record.brain == "nvidia"
    assert out.record.brain_model == "fake-model"
    assert out.record.brain_latency_s == 0.2
    # the kernel still decides: an unverified caller gets ASK_VERIFY
    assert out.record.decision == "ASK_VERIFY"


def test_pii_is_redacted_before_text_reaches_llm(monkeypatch):
    seen = {}

    def fake(provider, model, messages, **k):
        seen["user"] = messages[-1]["content"]
        return FakeResult('{"intent": "balance"}')

    monkeypatch.setattr(llm, "chat_provider", fake)
    p = llm_planner.plan_with_llm("meri customer id 55501234567 hai, balance batao", "nvidia", "m")
    assert p.intent == "balance"
    assert "55501234567" not in seen["user"]
    assert "XXXXXXX4567" in seen["user"]
    # slots still come from the raw utterance, locally
    assert p.slots.get("customer_id") == "55501234567"


def test_llm_options_shape():
    opts = llm_planner.options()
    assert isinstance(opts, list)
    for o in opts:
        assert {"provider", "model", "label"} <= set(o)
