from datetime import datetime, timezone

import pytest

from app.core import security
from app.core.config import Settings
from app.core.errors import UnsafeUrlError
from app.core.ratelimit import HostRateLimiter, RateLimitTimeout
from app.ingest import parsers
from app.ingest.quality import assess_quality
from app.ingest.text import chunk_text, content_hash, normalize_text, normalize_uri
from tests.conftest import make_pdf


def test_normalize_text_collapses_whitespace():
    assert normalize_text("a \t b\r\n\r\n\r\n\r\nc \n d") == "a b\n\nc\nd"


def test_hash_is_stable_across_whitespace_noise():
    assert content_hash(normalize_text("hello   world")) == content_hash(normalize_text("hello world "))


@pytest.mark.parametrize(
    "a,b",
    [
        ("HTTPS://Example.com/path/?b=2&a=1#frag", "https://example.com/path?a=1&b=2"),
        ("https://example.com/x?utm_source=tw&id=3", "https://example.com/x?id=3"),
        ("https://example.com:443/x", "https://example.com/x"),
    ],
)
def test_normalize_uri(a, b):
    assert normalize_uri(a) == b


def test_chunks_are_exact_slices_and_cover_text():
    text = normalize_text("\n\n".join(f"Paragraph {i}. " + "word " * 120 for i in range(12)))
    chunks = chunk_text(text)
    assert len(chunks) > 3
    for c in chunks:
        assert text[c.start : c.end] == c.text
    assert chunks[0].start == 0 and chunks[-1].end == len(text)
    for prev, nxt in zip(chunks, chunks[1:]):
        assert nxt.start <= prev.end  # overlap, no gaps
        assert nxt.start > prev.start  # progress


def test_chunk_unbroken_text_terminates():
    chunks = chunk_text("x" * 5000)
    assert chunks[-1].end == 5000


def test_short_text_single_chunk():
    assert len(chunk_text("short text here")) == 1


def test_quality_github_fresh_is_high_and_explained():
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    q = assess_quality("github", "x" * 2000, {"pushed_at": "2024-10-01T00:00:00Z", "license": "MIT"}, None, now)
    assert q.label == "high" and q.tier == "primary_technical"
    assert any("12 months" in r for r in q.rationale)
    assert "not the truth" in q.rationale[-1]


def test_quality_stale_archived_github_lower():
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    q = assess_quality("github", "x" * 400, {"pushed_at": "2019-01-01T00:00:00Z", "archived": True}, None, now)
    assert q.label == "low"


def test_quality_note_is_low_and_web_docs_beat_plain_web():
    assert assess_quality("note", "n" * 500, {}, None).label == "low"
    docs = assess_quality("web", "x" * 2000, {}, "https://docs.example.com/a")
    plain = assess_quality("web", "x" * 2000, {}, "https://example.com/a")
    assert docs.score > plain.score and docs.tier == "documentation"


def test_ratelimiter_waits_when_bucket_empty():
    t = [0.0]
    slept: list[float] = []

    def sleep(s):
        slept.append(s)
        t[0] += s

    rl = HostRateLimiter(1.0, 2, clock=lambda: t[0], sleep=sleep)
    rl.acquire("a.com"), rl.acquire("a.com")
    assert slept == []
    rl.acquire("a.com")
    assert slept and slept[0] == pytest.approx(1.0)
    rl.acquire("b.com")  # separate bucket
    assert len(slept) == 1


def test_ratelimiter_gives_up_beyond_max_wait():
    rl = HostRateLimiter(0.01, 1, clock=lambda: 0.0, sleep=lambda s: None, max_wait=5)
    rl.acquire("a.com")
    with pytest.raises(RateLimitTimeout):
        rl.acquire("a.com")


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "::ffff:127.0.0.1"])
def test_ssrf_blocks_non_public_ips(ip):
    with pytest.raises(UnsafeUrlError):
        security.validate_public_url(f"http://[{ip}]/" if ":" in ip else f"http://{ip}/")


def test_ssrf_blocks_hostname_resolving_private(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h: ["10.1.1.1"])
    with pytest.raises(UnsafeUrlError):
        security.validate_public_url("https://evil.example/")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.com/a", "https://user:pw@example.com/", "http:///x"])
def test_ssrf_rejects_bad_urls(url):
    with pytest.raises(UnsafeUrlError):
        security.validate_public_url(url)


def test_parse_html_strips_boilerplate():
    html = "<html><title>T</title><body><nav>menu</nav><script>x()</script><main><h1>Hi</h1><p>Body text</p></main></body></html>"
    title, text = parsers.parse_html(html)
    assert title == "T" and "Body text" in text and "menu" not in text and "x()" not in text


def test_parse_pdf_roundtrip_and_errors():
    title, text = parsers.parse_pdf(make_pdf("Hello decentralized world\nSecond line"))
    assert "Hello decentralized world" in text
    from app.core.errors import IngestError

    with pytest.raises(IngestError):
        parsers.parse_pdf(b"%PDF-1.4 garbage")
    with pytest.raises(IngestError):
        parsers.parse_plain(b"abc\x00\x01binary")


def test_settings_github_token_from_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "abc")
    assert Settings().github_token == "abc"
