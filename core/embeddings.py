"""Embedding providers. All return DIM-dimensional vectors so one pgvector column fits all."""

import hashlib
import math
import re

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.http import post_with_retry

DIM = 256
_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be but by for from has have i if in is it its my of on or our so that the "
    "their this to was we with you your can do not no me am im hi hello thanks please".split()
)


def _stem(token: str) -> str:
    """Minimal plural stemming so 'refund' matches 'refunds' and 'invoice' matches 'invoices'."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("sses", "xes", "ches", "shes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


class HashEmbedder:
    """Feature-hashing bag-of-words. Offline, deterministic, and good enough to prove the pipeline."""

    name = "hash"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    @staticmethod
    def _one(text: str) -> list[float]:
        vec = [0.0] * DIM
        for token in _TOKEN.findall(text.lower()):
            if token in _STOPWORDS:
                continue
            token = _stem(token)
            h = int(hashlib.md5(token.encode(), usedforsecurity=False).hexdigest(), 16)
            vec[h % DIM] += 1.0 if (h >> 64) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, api_key, model="text-embedding-3-small", client=None,
                 base_url="https://api.openai.com/v1"):  # fmt: skip
        self.api_key, self.model, self.base_url = api_key, model, base_url
        self.client = client or httpx.Client(timeout=30)

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = post_with_retry(
            self.client,
            f"{self.base_url}/embeddings",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"model": self.model, "input": texts, "dimensions": DIM},
        )
        resp.raise_for_status()
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]


def get_embedder():
    provider = settings.EMBEDDING_PROVIDER
    if provider == "hash":
        return HashEmbedder()
    if provider == "openai":
        if not settings.OPENAI_API_KEY:
            raise ImproperlyConfigured("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")
        return OpenAIEmbedder(settings.OPENAI_API_KEY)
    raise ImproperlyConfigured(f"Unknown EMBEDDING_PROVIDER: {provider}")
