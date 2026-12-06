"""HTTP with bounded retries + exponential backoff for transient errors."""
from __future__ import annotations
import time
import requests

RETRY_STATUS = {429, 500, 502, 503, 504}


def request(method: str, url: str, *, retries: int = 3, backoff: float = 2.0, timeout: int = 60, **kw) -> requests.Response:
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.request(method, url, timeout=timeout, **kw)
            if r.status_code in RETRY_STATUS and attempt < retries:
                time.sleep(backoff ** attempt)
                continue
            return r
        except (requests.ConnectionError, requests.Timeout) as e:
            last = e
            if attempt < retries:
                time.sleep(backoff ** attempt)
    raise last or RuntimeError(f"request failed: {url}")
