import json

import httpx
import pytest
import respx

from app.core import security
from tests.conftest import make_pdf

LONG = "Subnet research note about decentralized inference markets. " * 10


# ---------- meta / subnets ----------
def test_health_and_migrated_schema(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["github_authenticated"] is False


def test_subnet_crud_and_editable_profile(client):
    r = client.post("/api/subnets", json={"name": "Undecided"})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert r.json()["netuid"] is None
    r = client.patch(f"/api/subnets/{sid}", json={"netuid": 18, "description": "Cortex", "incentive_notes": "validators score"})
    assert r.json()["netuid"] == 18 and r.json()["incentive_notes"] == "validators score"
    assert client.post("/api/subnets", json={"name": "Dup", "netuid": 18}).status_code == 409
    assert client.get("/api/subnets").json()[0]["name"] == "Undecided"
    assert client.get("/api/subnets/999").status_code == 404
    assert client.delete(f"/api/subnets/{sid}").status_code == 204


def test_validation_error_envelope(client):
    r = client.post("/api/subnets", json={"name": "  "})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error" and err["details"]


def test_api_token_enforced_when_configured(client, monkeypatch):
    monkeypatch.setenv("FNI_API_TOKEN", "s3cret")
    from app.core.config import get_settings

    get_settings.cache_clear()
    assert client.get("/api/subnets").status_code == 401
    assert client.get("/api/subnets", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/subnets", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200


# ---------- notes + dedup ----------
def test_note_ingest_chunks_quality_and_dedup(client):
    sid = client.post("/api/subnets", json={"name": "S"}).json()["id"]
    r = client.post("/api/sources/note", json={"title": "N", "text": LONG, "subnet_id": sid})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "created"
    src = body["source"]
    assert src["kind"] == "note" and src["confidence_label"] == "low" and src["chunk_count"] >= 1
    assert src["quality_rationale"]

    # identical content (even with different whitespace) is deduplicated
    r2 = client.post("/api/sources/note", json={"title": "Other title", "text": LONG.replace(" ", "  ")})
    assert r2.status_code == 200 and r2.json()["status"] == "duplicate"
    assert r2.json()["source"]["id"] == src["id"]
    assert len(client.get("/api/sources").json()) == 1

    chunks = client.get(f"/api/sources/{src['id']}/chunks").json()
    full = client.get(f"/api/sources/{src['id']}").json()["raw_text"]
    assert all(full[c["start"] : c["end"]] == c["text"] for c in chunks)


def test_note_unknown_subnet_and_empty_text(client):
    assert client.post("/api/sources/note", json={"title": "x", "text": LONG, "subnet_id": 42}).status_code == 404
    r = client.post("/api/sources/note", json={"title": "x", "text": "hi"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "ingest_failed"


# ---------- uploads ----------
def test_upload_text_and_pdf(client):
    r = client.post("/api/sources/upload", files={"file": ("notes.md", LONG.encode(), "text/markdown")})
    assert r.status_code == 201 and r.json()["source"]["kind"] == "upload_text"

    pdf = make_pdf("Bittensor subnet design\nValidators score miners on useful work and latency.")
    r = client.post("/api/sources/upload", files={"file": ("paper.pdf", pdf, "application/pdf")})
    assert r.status_code == 201
    sid = r.json()["source"]["id"]
    assert r.json()["source"]["kind"] == "upload_pdf"
    assert "Validators score miners" in client.get(f"/api/sources/{sid}").json()["raw_text"]
    # same PDF again -> duplicate
    r = client.post("/api/sources/upload", files={"file": ("copy.pdf", pdf, "application/pdf")})
    assert r.json()["status"] == "duplicate"


def test_upload_rejections(client, monkeypatch):
    r = client.post("/api/sources/upload", files={"file": ("x.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert r.status_code == 422
    r = client.post("/api/sources/upload", files={"file": ("e.txt", b"", "text/plain")})
    assert r.status_code == 422
    r = client.post("/api/sources/upload", files={"file": ("b.txt", b"ab\x00cd" * 10, "text/plain")})
    assert r.status_code == 422
    r = client.post("/api/sources/upload", files={"file": ("bad.pdf", b"%PDF-1.4 nope", "application/pdf")})
    assert r.status_code == 422
    monkeypatch.setenv("FNI_MAX_UPLOAD_BYTES", "100")
    from app.core.config import get_settings

    get_settings.cache_clear()
    r = client.post("/api/sources/upload", files={"file": ("big.txt", b"a" * 500, "text/plain")})
    assert r.status_code == 413


# ---------- web ----------
HTML = "<html><head><title>Docs Page</title></head><body><main><p>" + ("Inference routing details. " * 80) + "</p></main></body></html>"


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_ingest_robots_and_update(client, respx_mock):
    respx_mock.get("https://docs.example.com/robots.txt").respond(404)
    page = respx_mock.get("https://docs.example.com/docs/a").respond(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})
    r = client.post("/api/sources/url", json={"url": "https://docs.example.com/docs/a?utm_source=x#top"})
    assert r.status_code == 201, r.text
    s = r.json()["source"]
    assert s["title"] == "Docs Page" and s["kind"] == "web" and s["quality_tier"] == "documentation"
    assert page.calls.last.request.headers["user-agent"].startswith("FNI-Research")

    # same URL again: unchanged
    r = client.post("/api/sources/url", json={"url": "https://docs.example.com/docs/a"})
    assert r.status_code == 200 and r.json()["status"] == "unchanged"

    # content changed at same URL: updated in place, chunks rebuilt
    page.respond(200, text=HTML.replace("routing", "scoring"), headers={"content-type": "text/html"})
    r = client.post("/api/sources/url", json={"url": "https://docs.example.com/docs/a"})
    assert r.json()["status"] == "updated" and r.json()["source"]["id"] == s["id"]
    assert "scoring" in client.get(f"/api/sources/{s['id']}").json()["raw_text"]
    assert len(client.get("/api/sources").json()) == 1


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_robots_disallow(client, respx_mock):
    respx_mock.get("https://blocked.example.com/robots.txt").respond(200, text="User-agent: *\nDisallow: /")
    page = respx_mock.get("https://blocked.example.com/x").respond(200, text=HTML)
    r = client.post("/api/sources/url", json={"url": "https://blocked.example.com/x"})
    assert r.status_code == 422 and "robots.txt" in r.json()["error"]["message"]
    assert not page.called


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_ssrf_and_redirect_to_private(client, respx_mock, monkeypatch):
    assert client.post("/api/sources/url", json={"url": "http://127.0.0.1:8000/admin"}).json()["error"]["code"] == "unsafe_url"
    assert client.post("/api/sources/url", json={"url": "file:///etc/passwd"}).status_code == 400

    # public host redirecting to a host that resolves to a private address
    monkeypatch.setattr(security, "resolve_host", lambda h: ["10.0.0.9"] if h == "internal.example" else ["93.184.216.34"])
    respx_mock.get("https://ok.example.com/robots.txt").respond(404)
    respx_mock.get("https://ok.example.com/r").respond(302, headers={"location": "https://internal.example/secret"})
    r = client.post("/api/sources/url", json={"url": "https://ok.example.com/r"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsafe_url"


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_errors(client, respx_mock):
    respx_mock.get("https://e.example.com/robots.txt").respond(404)
    respx_mock.get("https://e.example.com/missing").respond(404, text="no")
    assert client.post("/api/sources/url", json={"url": "https://e.example.com/missing"}).status_code == 422
    respx_mock.get("https://e.example.com/img").respond(200, content=b"\x89PNG", headers={"content-type": "image/png"})
    assert client.post("/api/sources/url", json={"url": "https://e.example.com/img"}).status_code == 422
    respx_mock.get("https://e.example.com/boom").mock(side_effect=httpx.ConnectError("nope"))
    assert client.post("/api/sources/url", json={"url": "https://e.example.com/boom"}).status_code == 502


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_size_cap(client, respx_mock, monkeypatch):
    monkeypatch.setenv("FNI_MAX_FETCH_BYTES", "1000")
    from app.core.config import get_settings
    from app.ingest.fetcher import get_fetcher

    get_settings.cache_clear(), get_fetcher.cache_clear()
    respx_mock.get("https://big.example.com/robots.txt").respond(404)
    respx_mock.get("https://big.example.com/p").respond(200, text="a" * 5000, headers={"content-type": "text/plain"})
    assert client.post("/api/sources/url", json={"url": "https://big.example.com/p"}).status_code == 413


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_web_pdf_url(client, respx_mock):
    respx_mock.get("https://files.example.com/robots.txt").respond(404)
    respx_mock.get("https://files.example.com/w.pdf").respond(
        200, content=make_pdf("Whitepaper on incentive design for miners"), headers={"content-type": "application/pdf"}
    )
    r = client.post("/api/sources/url", json={"url": "https://files.example.com/w.pdf"})
    assert r.status_code == 201 and "incentive design" in client.get(f"/api/sources/{r.json()['source']['id']}").json()["raw_text"]


# ---------- GitHub ----------
REPO = {
    "full_name": "opentensor/bittensor", "html_url": "https://github.com/opentensor/bittensor",
    "description": "Internet-scale neural networks", "stargazers_count": 1234, "forks_count": 200,
    "open_issues_count": 12, "language": "Python", "license": {"spdx_id": "MIT"}, "topics": ["ai", "blockchain"],
    "archived": False, "fork": False, "pushed_at": "2999-01-01T00:00:00Z", "created_at": "2020-01-01T00:00:00Z",
    "default_branch": "master", "homepage": "https://bittensor.com",
}
README = "# Bittensor\n\n" + "Bittensor is a protocol for incentivised machine intelligence. " * 40


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_github_unauthenticated_ingest(client, respx_mock):
    repo = respx_mock.get("https://api.github.com/repos/opentensor/bittensor").respond(200, json=REPO)
    respx_mock.get("https://api.github.com/repos/opentensor/bittensor/readme").respond(200, text=README)
    r = client.post("/api/sources/github", json={"repo": "https://github.com/opentensor/bittensor.git"})
    assert r.status_code == 201, r.text
    s = r.json()["source"]
    assert "authorization" not in {k.lower() for k in repo.calls.last.request.headers}
    assert s["kind"] == "github" and s["title"] == "opentensor/bittensor"
    assert s["source_metadata"]["stars"] == 1234 and s["source_metadata"]["authenticated"] is False
    assert s["confidence_label"] == "high"
    assert "incentivised machine intelligence" in client.get(f"/api/sources/{s['id']}").json()["raw_text"]

    # URL endpoint routes github.com/owner/repo to the same connector and dedups on canonical URL
    r = client.post("/api/sources/url", json={"url": "https://github.com/opentensor/bittensor/"})
    assert r.json()["status"] == "unchanged" and r.json()["source"]["id"] == s["id"]


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_github_token_is_sent_when_configured(client, respx_mock, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    from app.core.config import get_settings

    get_settings.cache_clear()
    repo = respx_mock.get("https://api.github.com/repos/o/r").respond(200, json={**REPO, "full_name": "o/r", "html_url": "https://github.com/o/r"})
    respx_mock.get("https://api.github.com/repos/o/r/readme").respond(404)
    r = client.post("/api/sources/github", json={"repo": "o/r"})
    assert r.status_code == 201 and r.json()["source"]["source_metadata"]["authenticated"] is True
    assert repo.calls.last.request.headers["authorization"] == "Bearer ghp_test"
    assert r.json()["source"]["source_metadata"]["has_readme"] is False


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_github_not_found_and_rate_limit(client, respx_mock):
    respx_mock.get("https://api.github.com/repos/no/pe").respond(404, json={})
    assert client.post("/api/sources/github", json={"repo": "no/pe"}).status_code == 422
    respx_mock.get("https://api.github.com/repos/rl/x").respond(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"}, json={})
    r = client.post("/api/sources/github", json={"repo": "rl/x"})
    assert r.status_code == 429
    assert "GITHUB_TOKEN" in r.json()["error"]["message"] and r.json()["error"]["details"]["reset_at"]
    assert client.post("/api/sources/github", json={"repo": "not a repo"}).status_code == 422


# ---------- arXiv ----------
ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/2401.01234v2</id><updated>2024-02-01T00:00:00Z</updated><published>2024-01-02T00:00:00Z</published>
<title>Decentralized
 Inference Markets</title><summary>  We study incentive-compatible markets
 for inference.  </summary>
<author><name>A. Researcher</name></author><author><name>B. Author</name></author>
<category term="cs.DC"/></entry></feed>"""


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_arxiv_ingest(client, respx_mock):
    api = respx_mock.get("https://export.arxiv.org/api/query", params={"id_list": "2401.01234"}).respond(200, text=ATOM)
    r = client.post("/api/sources/arxiv", json={"paper": "https://arxiv.org/pdf/2401.01234v2.pdf"})
    assert r.status_code == 201, r.text
    s = r.json()["source"]
    assert api.called and s["kind"] == "paper" and s["uri"] == "https://arxiv.org/abs/2401.01234"
    assert s["title"] == "Decentralized Inference Markets"
    assert s["source_metadata"]["authors"] == ["A. Researcher", "B. Author"]
    assert s["source_metadata"]["content_scope"] == "title_and_abstract_only"
    assert s["confidence_label"] == "medium"
    raw = client.get(f"/api/sources/{s['id']}").json()["raw_text"]
    assert "incentive-compatible markets for inference." in raw
    # URL endpoint reaches the same record
    assert client.post("/api/sources/url", json={"url": "https://arxiv.org/abs/2401.01234"}).json()["status"] == "unchanged"


@respx.mock(assert_all_mocked=False, assert_all_called=False)
def test_arxiv_bad_id_and_missing(client, respx_mock):
    assert client.post("/api/sources/arxiv", json={"paper": "not-an-id"}).status_code == 422
    respx_mock.get("https://export.arxiv.org/api/query").respond(200, text='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
    assert client.post("/api/sources/arxiv", json={"paper": "2401.99999"}).status_code == 422


def test_arxiv_xml_entity_bomb_rejected(client):
    from app.ingest.connectors import ET

    bomb = '<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "x"><!ENTITY b "&a;&a;">]><l>&b;</l>'
    with pytest.raises(Exception):
        ET.fromstring(bomb)


# ---------- listing / filters / delete ----------
def test_list_filters_and_delete(client):
    s1 = client.post("/api/subnets", json={"name": "A"}).json()["id"]
    client.post("/api/sources/note", json={"title": "a", "text": LONG, "subnet_id": s1})
    client.post("/api/sources/note", json={"title": "b", "text": LONG + " different"})
    client.post("/api/sources/upload", files={"file": ("n.txt", (LONG + "upload").encode(), "text/plain")})
    assert len(client.get("/api/sources").json()) == 3
    assert len(client.get(f"/api/sources?subnet_id={s1}").json()) == 1
    assert len(client.get("/api/sources?kind=upload_text").json()) == 1
    assert len(client.get("/api/sources?confidence=low").json()) == 3
    assert client.get("/api/sources?confidence=bogus").status_code == 422
    sid = client.get("/api/sources").json()[0]["id"]
    assert client.delete(f"/api/sources/{sid}").status_code == 204
    assert client.get(f"/api/sources/{sid}").status_code == 404
    # deleting a subnet keeps its sources
    assert client.delete(f"/api/subnets/{s1}").status_code == 204
    assert all(s["subnet_id"] is None for s in client.get("/api/sources").json())
