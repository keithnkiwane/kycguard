"""Case-note drafting. The LLM never decides anything: it turns the engine's findings
into a readable note for the analyst. Its output is checked against the facts and,
if it drops a finding, invents one, or states a different recommendation, the note
is replaced by the deterministic template and the fallback is logged.

Provider classes for Anthropic and OpenAI-compatible APIs use only the standard
library. They are written to the public API shapes but have NOT been exercised
against live endpoints in this repo's tests; the mock provider is the tested path."""

import json
import os
import re
import urllib.request

from . import policy

DECISION_WORDS = (policy.APPROVE, policy.REVIEW, policy.REJECT)


def facts_from(result: dict) -> dict:
    """Only what the note may use: IDs, check codes, summaries, evidence. No raw personal data."""
    return {
        "applicant_id": result["applicant_id"], "recommendation": result["decision"],
        "next_step": result["next_step"],
        "findings": [{"check": f["check"], "summary": f["summary"], "evidence": f["evidence"]}
                     for f in result["findings"]],
        "cleared": result["cleared"],
    }


class MockProvider:
    name = "mock"

    def write(self, facts: dict) -> str:
        lines = [f"Applicant {facts['applicant_id']}: recommendation {facts['recommendation']} "
                 f"(next step: {facts['next_step']})."]
        if not facts["findings"]:
            lines.append("No findings. All automated checks passed.")
        for f in facts["findings"]:
            lines.append(f"[{f['check']}] {f['summary']} Evidence: {json.dumps(f['evidence'], sort_keys=True)}")
        for c in facts["cleared"]:
            lines.append(f"Cleared near-match {c['entry']} ({c['check']}, similarity {c['similarity']}): {c['reason']}.")
        return "\n".join(lines)


PROMPT = """You write a short KYC case note for a compliance analyst.
Use ONLY the facts below. Do not add facts, guesses, or advice about the person.
State the recommendation exactly as given. Mention every finding by its code in square brackets, e.g. [pep_match].
Do not use any other square brackets. Maximum 120 words. Do not include personal data.

FACTS (JSON):
{facts}
"""


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key=None, model=None):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.model = model or os.environ.get("KYC_LLM_MODEL", "claude-sonnet-5-5")

    def write(self, facts: dict) -> str:
        body = json.dumps({"model": self.model, "max_tokens": 400,
                           "messages": [{"role": "user", "content": PROMPT.format(facts=json.dumps(facts))}]})
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body.encode(), headers={
            "x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())["content"][0]["text"]


class OpenAICompatProvider:
    """Works with OpenAI and OpenAI-compatible endpoints (set KYC_LLM_BASE_URL)."""
    name = "openai-compatible"

    def __init__(self, api_key=None, model=None, base_url=None):
        self.api_key = api_key or os.environ.get("KYC_LLM_API_KEY", "")
        self.model = model or os.environ.get("KYC_LLM_MODEL", "")
        self.base_url = (base_url or os.environ.get("KYC_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")

    def write(self, facts: dict) -> str:
        body = json.dumps({"model": self.model, "max_tokens": 400,
                           "messages": [{"role": "user", "content": PROMPT.format(facts=json.dumps(facts))}]})
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=body.encode(), headers={
            "authorization": f"Bearer {self.api_key}", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())["choices"][0]["message"]["content"]


def provider_from_env():
    choice = os.environ.get("KYC_LLM_PROVIDER", "mock").lower()
    if choice == "anthropic":
        return AnthropicProvider()
    if choice in ("openai", "xai", "openai-compatible"):
        return OpenAICompatProvider()
    return MockProvider()


def validate_note(text: str, facts: dict):
    """Returns (ok, reason). The note must be grounded in the facts."""
    if not isinstance(text, str) or not text.strip():
        return False, "empty note"
    expected = {f["check"] for f in facts["findings"]}
    cited = set(re.findall(r"\[([a-z_]+)\]", text))
    if expected - cited:
        return False, f"missing findings: {sorted(expected - cited)}"
    if cited - expected:
        return False, f"unknown finding codes: {sorted(cited - expected)}"
    mentioned = {w for w in DECISION_WORDS if re.search(rf"\b{w}\b", text)}
    if mentioned != {facts["recommendation"]}:
        return False, f"recommendation mismatch: {sorted(mentioned)} vs {facts['recommendation']}"
    return True, None


def draft_note(result: dict, provider=None) -> dict:
    facts = facts_from(result)
    provider = provider or MockProvider()
    fallback_reason = None
    try:
        text = provider.write(facts)
        ok, fallback_reason = validate_note(text, facts)
    except Exception as e:                      # network error, bad key, malformed reply
        ok, text, fallback_reason = False, "", f"provider error: {type(e).__name__}"
    if not ok:
        text = MockProvider().write(facts)
    return {"text": text, "provider": getattr(provider, "name", "custom"),
            "fallback_used": not ok, "fallback_reason": fallback_reason}
