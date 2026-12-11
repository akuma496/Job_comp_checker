import threading
import time

import requests

# Generic on purpose: no personal contact details go out with requests.
USER_AGENT = "job-comp-checker/0.2 (personal research tool)"

_MIN_DELAY_SECONDS = 1.0
_MAX_RETRY_AFTER_SECONDS = 30.0
_TIMEOUT_SECONDS = 15

_session = requests.Session()
_lock = threading.Lock()
_last_request_at: dict[str, float] = {}


def _wait_for_host(host: str) -> None:
    with _lock:
        elapsed = time.monotonic() - _last_request_at.get(host, 0.0)
        if elapsed < _MIN_DELAY_SECONDS:
            time.sleep(_MIN_DELAY_SECONDS - elapsed)
        _last_request_at[host] = time.monotonic()


def _retry_after_seconds(response: requests.Response) -> float:
    try:
        return min(float(response.headers.get("Retry-After", _MIN_DELAY_SECONDS)), _MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        return _MIN_DELAY_SECONDS


def polite_get(url: str, **kwargs) -> requests.Response:
    """GET with a fixed User-Agent and at least 1 s between requests to the same
    host. Retries once on a 5xx, a 429 (honoring Retry-After, capped at 30 s), or a
    connection error/timeout. Raises requests.RequestException if the retry fails."""
    host = requests.utils.urlparse(url).netloc
    headers = kwargs.pop("headers", {})
    headers.setdefault("User-Agent", USER_AGENT)
    kwargs.setdefault("timeout", _TIMEOUT_SECONDS)

    for attempt in range(2):
        _wait_for_host(host)
        try:
            response = _session.get(url, headers=headers, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 1:
                raise
            time.sleep(_MIN_DELAY_SECONDS)
            continue
        if attempt == 0 and response.status_code == 429:
            time.sleep(_retry_after_seconds(response))
            continue
        if attempt == 0 and response.status_code >= 500:
            time.sleep(_MIN_DELAY_SECONDS)
            continue
        return response
    return response
