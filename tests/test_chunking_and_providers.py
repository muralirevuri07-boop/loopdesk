import json

import httpx
import pytest
from django.core.exceptions import ImproperlyConfigured

from core.embeddings import DIM, HashEmbedder, OpenAIEmbedder, get_embedder
from core.llm import AnthropicLLM, FakeLLM, GroqLLM, LLMError, get_llm, parse_json
from knowledge.chunking import chunk_text


def test_chunking_packs_paragraphs_and_splits_long_ones():
    text = "para one\n\npara two\n\n" + "x" * 1000
    chunks = chunk_text(text, max_chars=300, overlap=50)
    assert chunks[0] == "para one\n\npara two"
    assert all(len(c) <= 300 for c in chunks)
    assert len(chunks) == 5  # 1 packed chunk + 4 windows over the 1000-char paragraph


def test_chunking_empty_text():
    assert chunk_text("  \n\n ") == []


def test_hash_embedder_is_deterministic_normalised_and_semantic():
    emb = HashEmbedder()
    a, b, c = emb.embed(["reset my password", "how to reset password", "invoice refund payment"])
    assert len(a) == DIM and emb.embed(["reset my password"])[0] == a
    assert abs(sum(v * v for v in a) - 1) < 1e-9
    dot = lambda x, y: sum(p * q for p, q in zip(x, y, strict=True))  # noqa: E731
    assert dot(a, b) > dot(a, c)


def test_openai_embedder_request_shape_and_ordering():
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        assert body["dimensions"] == DIM and request.headers["authorization"] == "Bearer k"
        return httpx.Response(200, json={"data": [
            {"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]},
        ]})  # fmt: skip

    emb = OpenAIEmbedder("k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert emb.embed(["a", "b"]) == [[1.0], [2.0]]


def test_anthropic_request_and_parsing():
    def handler(request: httpx.Request):
        assert request.headers["x-api-key"] == "k"
        body = json.loads(request.content)
        assert body["system"] == "sys" and body["messages"][0]["content"] == "usr"
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": '{"a": 1}'}],
            "usage": {"input_tokens": 5, "output_tokens": 7},
        })  # fmt: skip

    llm = AnthropicLLM("k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = llm.complete(task="t", system="sys", user="usr")
    assert (res.text, res.input_tokens, res.output_tokens) == ('{"a": 1}', 5, 7)


def test_groq_request_and_parsing():
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "hi"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4},
        })  # fmt: skip

    llm = GroqLLM("k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = llm.complete(task="t", system="s", user="u")
    assert (res.text, res.input_tokens, res.output_tokens) == ("hi", 3, 4)


def test_http_errors_propagate_after_retries(monkeypatch):
    monkeypatch.setattr("core.http.time.sleep", lambda s: None)
    llm = GroqLLM("k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429))))
    with pytest.raises(httpx.HTTPStatusError):
        llm.complete(task="t", system="s", user="u")


@pytest.mark.parametrize("text", ['{"a": 1}', 'Sure!\n```json\n{"a": 1}\n```', 'noise {"a": 1} trailing'])
def test_parse_json_tolerates_fences_and_chatter(text):
    assert parse_json(text) == {"a": 1}


@pytest.mark.parametrize("text", ["no json here", "{broken", "[1, 2]"])
def test_parse_json_rejects_garbage(text):
    with pytest.raises(LLMError):
        parse_json(text)


def test_fake_llm_unknown_task_raises():
    with pytest.raises(LLMError):
        FakeLLM().complete(task="nope", system="", user="{}")


def test_provider_factories(settings):
    settings.LLM_PROVIDER, settings.EMBEDDING_PROVIDER = "fake", "hash"
    assert isinstance(get_llm(), FakeLLM) and isinstance(get_embedder(), HashEmbedder)
    settings.LLM_PROVIDER, settings.ANTHROPIC_API_KEY = "anthropic", "k"
    assert get_llm().name == "anthropic"
    settings.LLM_PROVIDER, settings.GROQ_API_KEY = "groq", "k"
    assert get_llm().name == "groq"
    settings.EMBEDDING_PROVIDER, settings.OPENAI_API_KEY = "openai", "k"
    assert get_embedder().name == "openai"


@pytest.mark.parametrize(
    "llm,emb",
    [("anthropic", "hash"), ("groq", "hash"), ("bogus", "hash"), ("fake", "openai"), ("fake", "bogus")],
)
def test_factories_reject_missing_keys_and_unknown_providers(settings, llm, emb):
    settings.LLM_PROVIDER, settings.EMBEDDING_PROVIDER = llm, emb
    settings.ANTHROPIC_API_KEY = settings.GROQ_API_KEY = settings.OPENAI_API_KEY = ""
    with pytest.raises(ImproperlyConfigured):
        get_llm()
        get_embedder()
