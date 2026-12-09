"""Small JSON client: polite spacing per host, retries on throttling."""
from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

USER_AGENT = "betarb-scanner/0.1 (read-only odds research)"
MIN_INTERVAL = 0.2  # seconds between calls to the same host
RETRY_STATUS = {429, 500, 502, 503, 504}

_last_call: dict[str, float] = {}
request_counts: Counter[str] = Counter()


class HttpError(RuntimeError):
    pass


def request_json(url: str, *, params: dict | None = None, body: object | None = None,
                 timeout: float = 25, retries: int = 2,
                 headers: dict[str, str] | None = None) -> object:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
    host = urllib.parse.urlsplit(url).netloc
    extra = headers or {}
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip", **extra}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"

    for attempt in range(retries + 1):
        wait = MIN_INTERVAL - (time.monotonic() - _last_call.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()
        request_counts[host] += 1
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in RETRY_STATUS and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise HttpError(f"{host} returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise HttpError(f"{host} failed: {exc}") from exc
    raise HttpError(f"{host} failed")
