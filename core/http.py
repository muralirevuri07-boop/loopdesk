import time

import httpx

RETRYABLE = {429, 500, 502, 503, 504}


def post_with_retry(client: httpx.Client, url: str, *, attempts: int = 4, **kwargs) -> httpx.Response:
    """POST, retrying rate limits (429) and transient server errors with backoff.

    Honours a numeric Retry-After header (capped at 30s). Other 4xx errors are not retried."""
    for attempt in range(1, attempts + 1):
        resp = client.post(url, **kwargs)
        if resp.status_code not in RETRYABLE or attempt == attempts:
            resp.raise_for_status()
            return resp
        try:
            delay = float(resp.headers["retry-after"])
        except (KeyError, ValueError):
            delay = float(2**attempt)
        time.sleep(min(delay, 30.0))
    raise AssertionError("unreachable")  # pragma: no cover
