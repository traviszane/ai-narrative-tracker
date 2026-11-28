"""Small HTTP client for the sources: clear User-Agent, per-host spacing, retries on 429/5xx.

Standard library only. Tests replace `fetch` on the client with recorded responses.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from .config import Config

log = logging.getLogger(__name__)
MAX_BYTES = 10_000_000  # refuse anything larger


class SourceError(Exception):
    """A source could not be reached or answered with an error."""


class HttpClient:
    def __init__(self, config: Config, sleep=time.sleep, clock=time.monotonic) -> None:
        http = config.section("http")
        self.user_agent = http.get("user_agent", "ai-narrative-tracker")
        self.timeout = float(http.get("timeout", 30))
        self.max_retries = int(http.get("max_retries", 2))
        self.retry_delay = float(http.get("retry_delay", 10.0))
        self.sleep = sleep
        self.clock = clock
        self._last: dict[str, float] = {}

    def get_json(self, url: str, params: dict | None = None, *, headers: dict | None = None,
                 min_interval: float = 0.0) -> Any:
        body = self.request(url, params, headers=headers, min_interval=min_interval)
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise SourceError(f"{_host(url)}: response was not JSON ({body[:120]!r})") from exc

    def get_text(self, url: str, params: dict | None = None, *, min_interval: float = 0.0,
                 max_retries: int | None = None, retry_delay: float | None = None) -> str:
        return self.request(url, params, min_interval=min_interval, max_retries=max_retries,
                            retry_delay=retry_delay)

    def post_json(self, url: str, payload: dict, *, min_interval: float = 0.0) -> Any:
        body = self.request(url, data=json.dumps(payload).encode(),
                            headers={"Content-Type": "application/json"}, min_interval=min_interval)
        return json.loads(body)

    def request(self, url: str, params: dict | None = None, *, data: bytes | None = None,
                headers: dict | None = None, min_interval: float = 0.0,
                max_retries: int | None = None, retry_delay: float | None = None) -> str:
        """GET (or POST with `data`). Retries 429 and 5xx with exponential backoff, honoring a
        numeric Retry-After header when it asks for longer."""
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
        retries = self.max_retries if max_retries is None else max_retries
        base = self.retry_delay if retry_delay is None else retry_delay
        attempt = 0
        while True:
            self._space(url, min_interval)
            delay = base * 2**attempt
            try:
                body = self.fetch(url, data=data, headers=headers or {})
                self._done(url)
                return body
            except urllib.error.HTTPError as exc:
                self._done(url)
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt >= retries:
                    raise SourceError(f"{_host(url)}: HTTP {exc.code}{_error_detail(exc)}") from exc
                delay = max(delay, _retry_after(exc))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                self._done(url)
                if attempt >= retries:
                    raise SourceError(f"{_host(url)}: {exc}") from exc
            log.info("%s: retrying in %.0fs", _host(url), delay)
            self.sleep(delay)
            attempt += 1

    def fetch(self, url: str, *, data: bytes | None, headers: dict) -> str:
        req = urllib.request.Request(url, data=data, headers={"User-Agent": self.user_agent, **headers})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise SourceError(f"{_host(url)}: response too large")
            raw = _gunzip(raw, url)  # some servers gzip even when not asked (deepmind.google)
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")

    def _space(self, url: str, min_interval: float) -> None:
        host = _host(url)
        last = self._last.get(host)
        if last is not None and min_interval > 0:
            wait = min_interval - (self.clock() - last)
            if wait > 0:
                self.sleep(wait)
        self._last[host] = self.clock()

    def _done(self, url: str) -> None:
        """Spacing counts from the end of a request, so slow responses don't shorten the gap."""
        self._last[_host(url)] = self.clock()


def _gunzip(raw: bytes, url: str) -> bytes:
    if not raw.startswith(b"\x1f\x8b"):
        return raw
    decoder = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    out = decoder.decompress(raw, MAX_BYTES + 1)
    if len(out) > MAX_BYTES:
        raise SourceError(f"{_host(url)}: response too large")
    return out


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """The API's own error code/message (e.g. Bluesky's {"error": ..., "message": ...})."""
    try:
        body = exc.read(2000).decode("utf-8", errors="replace") if exc.fp else ""
        data = json.loads(body)
    except (ValueError, OSError, AttributeError):
        return ""
    if not isinstance(data, dict):
        return ""
    parts = [str(data[k])[:200] for k in ("error", "message") if data.get(k)]
    return f" ({': '.join(parts)})" if parts else ""


def _retry_after(exc: urllib.error.HTTPError) -> float:
    try:
        return min(float((exc.headers or {}).get("Retry-After", 0)), 300.0)
    except (TypeError, ValueError):
        return 0.0


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc
