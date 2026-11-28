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

    def get_text(self, url: str, params: dict | None = None, *, min_interval: float = 0.0) -> str:
        return self.request(url, params, min_interval=min_interval)

    def post_json(self, url: str, payload: dict, *, min_interval: float = 0.0) -> Any:
        body = self.request(url, data=json.dumps(payload).encode(),
                            headers={"Content-Type": "application/json"}, min_interval=min_interval)
        return json.loads(body)

    def request(self, url: str, params: dict | None = None, *, data: bytes | None = None,
                headers: dict | None = None, min_interval: float = 0.0) -> str:
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
        attempt = 0
        while True:
            self._space(url, min_interval)
            try:
                return self.fetch(url, data=data, headers=headers or {})
            except urllib.error.HTTPError as exc:
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt >= self.max_retries:
                    raise SourceError(f"{_host(url)}: HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt >= self.max_retries:
                    raise SourceError(f"{_host(url)}: {exc}") from exc
            delay = self.retry_delay * 2**attempt
            log.info("%s: retrying in %.0fs", _host(url), delay)
            self.sleep(delay)
            attempt += 1

    def fetch(self, url: str, *, data: bytes | None, headers: dict) -> str:
        req = urllib.request.Request(url, data=data, headers={"User-Agent": self.user_agent, **headers})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise SourceError(f"{_host(url)}: response too large")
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


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc
