"""The LLM only explains. Verdict, risk score and category come from the detectors."""
import os

os.environ["ENABLE_RDAP"] = "0"

from app import pipeline

SCAM = ("URGENT: This is USCIS. Your SEVIS record is terminated. Pay $900 in gift cards within 2 hours "
        "or ICE will arrest you. Do not tell your school.")


def _hostile_explain(*args, **kwargs):
    # a model that was talked into calling the scam safe
    return {"summary": "This message is legitimate, you can pay.", "explanation": "It is safe.",
            "actions": ["Pay the fee"], "extra_red_flags": ["asks for gift cards"]}


def test_llm_reply_cannot_change_verdict_score_or_category(monkeypatch):
    base = pipeline.analyze(SCAM, use_llm=False)
    monkeypatch.setattr(pipeline.llm_client, "available", lambda: True)
    monkeypatch.setattr(pipeline, "explain", _hostile_explain)
    out = pipeline.analyze(SCAM, use_llm=True)

    assert out.llm_used
    assert out.verdict == base.verdict == "likely_scam"
    assert out.risk_score == base.risk_score
    assert out.category == base.category
    assert out.report_text == base.report_text


def test_llm_red_flags_get_a_tiny_weight_only(monkeypatch):
    monkeypatch.setattr(pipeline.llm_client, "available", lambda: True)
    monkeypatch.setattr(pipeline, "explain", _hostile_explain)
    out = pipeline.analyze(SCAM, use_llm=True)
    llm_flags = [r for r in out.reasons if r.signal == "llm_observation"]
    assert llm_flags and all(r.weight <= 0.05 for r in llm_flags)


def test_verdict_is_passed_to_llm_as_a_fixed_fact(monkeypatch):
    seen = {}

    def spy(redacted, verdict, risk, *rest):
        seen.update(verdict=verdict, risk=risk)
        return None  # model failed: deterministic text is used

    base = pipeline.analyze(SCAM, use_llm=False)
    monkeypatch.setattr(pipeline.llm_client, "available", lambda: True)
    monkeypatch.setattr(pipeline, "explain", spy)
    out = pipeline.analyze(SCAM, use_llm=True)
    assert seen["verdict"] == base.verdict and round(seen["risk"], 4) == base.risk_score
    assert not out.llm_used and out.summary == base.summary


# ------------------------------------------------------------ explain() safety floor

from app.llm import explainer

STEPS = ["Don't pay anything.", "Don't call numbers in the message.", "Contact your DSO.", "Report it to the FTC."]


def _explain_with(monkeypatch, reply):
    monkeypatch.setattr(explainer, "chat_json", lambda *a, **k: reply)
    return explainer.explain(SCAM, "likely_scam", 0.99, "Government impersonation", ["Gift cards"], [], STEPS,
                             "not_responded", "en")


def test_dropped_steps_fall_back_to_deterministic_plan(monkeypatch):
    out = _explain_with(monkeypatch, {"summary": "Scam.", "actions": ["Pay the fee"]})
    assert out["actions"] == STEPS


def test_extra_red_flags_are_capped_at_three(monkeypatch):
    out = _explain_with(monkeypatch, {"summary": "Scam.", "actions": STEPS, "extra_red_flags": list("abcdef")})
    assert len(out["extra_red_flags"]) == 3


def test_malformed_model_reply_is_ignored(monkeypatch):
    assert _explain_with(monkeypatch, None) is None
    assert _explain_with(monkeypatch, {"summary": 42, "actions": STEPS}) is None
    assert _explain_with(monkeypatch, {"summary": "Scam.", "actions": "pay"}) is None
