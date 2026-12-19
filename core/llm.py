"""LLM providers behind one interface: complete(task=..., system=..., user=...) -> LLMResult."""

import json
import re
from dataclasses import dataclass

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.http import post_with_retry


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


def parse_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (tolerates code fences and chatter)."""
    cleaned = re.sub(r"```(?:json)?", "", text)
    start = cleaned.find("{")
    if start == -1:
        raise LLMError(f"No JSON object in model reply: {text[:200]!r}")
    try:
        obj, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    except json.JSONDecodeError as exc:
        raise LLMError(f"Invalid JSON in model reply: {exc}") from exc
    if not isinstance(obj, dict):
        raise LLMError("Model reply JSON is not an object")
    return obj


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, api_key, model="claude-haiku-5-5", client=None):
        self.api_key, self.model = api_key, model
        self.client = client or httpx.Client(timeout=60)

    def complete(self, *, task: str, system: str, user: str) -> LLMResult:
        resp = post_with_retry(
            self.client,
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            json={
                "model": self.model,
                "max_tokens": 1024,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        usage = data.get("usage", {})
        return LLMResult(text, usage.get("input_tokens", 0), usage.get("output_tokens", 0))


class GroqLLM:
    name = "groq"

    def __init__(self, api_key, model="llama-3.3-70b-versatile", client=None):
        self.api_key, self.model = api_key, model
        self.client = client or httpx.Client(timeout=60)

    def complete(self, *, task: str, system: str, user: str) -> LLMResult:
        resp = post_with_retry(
            self.client,
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        usage = data.get("usage", {})
        return LLMResult(
            data["choices"][0]["message"]["content"],
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


_CATEGORY_WORDS = {
    "legal": ["lawsuit", "gdpr", "attorney", "subpoena", "legal", "lawyer"],
    "billing": ["invoice", "charge", "refund", "payment", "billing", "subscription", "price"],
    "account": ["password", "login", "log in", "sign in", "account", "2fa", "locked"],
    "technical": ["error", "crash", "bug", "broken", "not working", "fails", "timeout", "slow"],
}
_HIGH_PRIORITY = ["urgent", "asap", "outage", "down", "production", "immediately"]


class FakeLLM:
    """Deterministic stand-in so the whole pipeline runs (and is testable) with no API key."""

    name = "fake"

    def complete(self, *, task: str, system: str, user: str) -> LLMResult:
        payload = json.loads(user)
        if task == "triage":
            text = f"{payload['subject']} {payload['body']}".lower()
            category = next(
                (c for c, words in _CATEGORY_WORDS.items() if any(w in text for w in words)),
                "general",
            )
            priority = "high" if any(w in text for w in _HIGH_PRIORITY) else "medium"
            out = {"category": category, "priority": priority, "confidence": 0.8}
        elif task == "draft":
            passages = payload.get("passages", [])
            top = passages[0] if passages else None
            reply = (
                f"Hi,\n\nThanks for getting in touch. {top['text'].strip()}\n\nBest regards,\nSupport"
                if top
                else "Thanks for getting in touch. We are looking into this."
            )
            out = {"reply": reply, "confidence": round(min(0.95, (top["score"] * 2) if top else 0.2), 2)}
        else:
            raise LLMError(f"FakeLLM does not know task {task!r}")
        return LLMResult(json.dumps(out))


def get_llm():
    provider = settings.LLM_PROVIDER
    if provider == "fake":
        return FakeLLM()
    if provider == "anthropic":
        if not settings.ANTHROPIC_API_KEY:
            raise ImproperlyConfigured("ANTHROPIC_API_KEY is required for LLM_PROVIDER=anthropic")
        return AnthropicLLM(settings.ANTHROPIC_API_KEY, settings.LLM_MODEL or "claude-haiku-5-5")
    if provider == "groq":
        if not settings.GROQ_API_KEY:
            raise ImproperlyConfigured("GROQ_API_KEY is required for LLM_PROVIDER=groq")
        return GroqLLM(settings.GROQ_API_KEY, settings.LLM_MODEL or "llama-3.3-70b-versatile")
    raise ImproperlyConfigured(f"Unknown LLM_PROVIDER: {provider}")
