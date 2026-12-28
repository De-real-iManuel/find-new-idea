"""Guarded HTTP fetching: SSRF checks on every hop, robots.txt, size cap, per-host rate limiting."""
from dataclasses import dataclass
from functools import lru_cache
from urllib import robotparser
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import IngestError, PayloadTooLarge, UpstreamError
from app.core.logging import get_logger
from app.core.ratelimit import HostRateLimiter, RateLimitTimeout
from app.core.security import validate_public_url

log = get_logger(__name__)


@dataclass
class FetchResult:
    url: str  # final URL after redirects
    status_code: int
    headers: httpx.Headers
    content: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def text(self) -> str:
        enc = httpx.Response(200, headers=self.headers).encoding or "utf-8"
        return self.content.decode(enc, errors="replace")


class Fetcher:
    def __init__(self, settings: Settings | None = None, limiter: HostRateLimiter | None = None):
        self.s = settings or get_settings()
        self.limiter = limiter or HostRateLimiter(
            self.s.rate_limit_default_rps,
            self.s.rate_limit_burst,
            per_host_rps={"api.github.com": self.s.rate_limit_github_rps},
        )
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}

    def _request(self, url: str, headers: dict[str, str]) -> FetchResult:
        """Single hop, no redirect following. Enforces rate limit and byte cap."""
        host = urlsplit(url).hostname or ""
        try:
            self.limiter.acquire(host)
        except RateLimitTimeout as e:
            raise UpstreamError(str(e)) from e
        h = {"User-Agent": self.s.user_agent, **headers}
        try:
            with httpx.Client(timeout=self.s.http_timeout_seconds, follow_redirects=False) as client:
                with client.stream("GET", url, headers=h) as r:
                    buf = bytearray()
                    for part in r.iter_bytes():
                        buf.extend(part)
                        if len(buf) > self.s.max_fetch_bytes:
                            raise PayloadTooLarge(f"Response exceeds {self.s.max_fetch_bytes} bytes")
                    return FetchResult(str(r.url), r.status_code, r.headers, bytes(buf))
        except httpx.TimeoutException as e:
            raise UpstreamError(f"Timed out fetching {host}") from e
        except httpx.HTTPError as e:
            raise UpstreamError(f"Network error fetching {host}: {type(e).__name__}") from e

    def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        *,
        check_public: bool = True,
        use_robots: bool = False,
    ) -> FetchResult:
        headers = headers or {}
        current = url
        for _ in range(self.s.max_redirects + 1):
            if check_public:
                validate_public_url(current)
            if use_robots and self.s.respect_robots_txt and not self._robots_allows(current):
                raise IngestError("Fetching this URL is disallowed by the site's robots.txt", {"url": current})
            res = self._request(current, headers)
            if res.status_code in (301, 302, 303, 307, 308) and "location" in res.headers:
                current = urljoin(current, res.headers["location"])
                continue
            return res
        raise IngestError("Too many redirects")

    def _robots_allows(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            rp: robotparser.RobotFileParser | None = robotparser.RobotFileParser()
            try:
                res = self.get(f"{origin}/robots.txt", check_public=True, use_robots=False)
                if res.status_code >= 500:
                    rp = None  # RFC 9309: server errors mean disallow
                elif res.status_code >= 400:
                    rp.parse([])  # no robots file: everything allowed
                else:
                    rp.parse(res.text.splitlines())
            except (UpstreamError, IngestError):
                rp = robotparser.RobotFileParser()
                rp.parse([])
            self._robots[origin] = rp
        rp = self._robots[origin]
        return rp is not None and rp.can_fetch(self.s.user_agent, url)


@lru_cache
def get_fetcher() -> Fetcher:
    return Fetcher()
