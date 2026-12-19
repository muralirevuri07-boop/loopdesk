import httpx
import pytest

from core.http import post_with_retry


def client_with(statuses, headers=None):
    calls = []

    def handler(request):
        status = statuses[min(len(calls), len(statuses) - 1)]
        calls.append(status)
        return httpx.Response(status, json={"ok": status == 200}, headers=headers or {})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr("core.http.time.sleep", recorded.append)
    return recorded


def test_retries_rate_limit_then_succeeds_honouring_retry_after(sleeps):
    client, calls = client_with([429, 429, 200], headers={"retry-after": "1.5"})
    assert post_with_retry(client, "http://x/").status_code == 200
    assert calls == [429, 429, 200] and sleeps == [1.5, 1.5]


def test_gives_up_after_the_attempt_limit(sleeps):
    client, calls = client_with([503])
    with pytest.raises(httpx.HTTPStatusError):
        post_with_retry(client, "http://x/")
    assert len(calls) == 4 and len(sleeps) == 3


def test_does_not_retry_client_errors(sleeps):
    client, calls = client_with([400])
    with pytest.raises(httpx.HTTPStatusError):
        post_with_retry(client, "http://x/")
    assert calls == [400] and sleeps == []


def test_falls_back_to_exponential_backoff_and_caps_long_waits(sleeps):
    client, _ = client_with([500, 429, 200])
    post_with_retry(client, "http://x/")
    assert sleeps == [2.0, 4.0]  # 2**attempt, no header
    sleeps.clear()
    client, _ = client_with([429, 200], headers={"retry-after": "120"})
    post_with_retry(client, "http://x/")
    assert sleeps == [30.0]  # capped
