import json
import re
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from defusedxml import ElementTree as ET

from app.core.config import get_settings
from app.core.errors import IngestError, UpstreamError, UpstreamRateLimited
from app.core.logging import get_logger
from app.ingest import parsers
from app.ingest.documents import IngestedDocument
from app.ingest.fetcher import Fetcher

log = get_logger(__name__)

_GH_REPO = re.compile(r"^(?:https?://(?:www\.)?github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_ARXIV_NEW = re.compile(r"\d{4}\.\d{4,5}")
_ARXIV_OLD = re.compile(r"[a-z\-]+(?:\.[A-Z]{2})?/\d{7}")
README_CAP = 200_000
_NS = {"a": "http://www.w3.org/2005/Atom", "ax": "http://arxiv.org/schemas/atom"}


# ---------- URL routing ----------
def classify_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    segs = [s for s in parts.path.split("/") if s]
    if host == "github.com" and len(segs) == 2:
        return "github"
    if host in ("arxiv.org", "export.arxiv.org") and segs and segs[0] in ("abs", "pdf"):
        return "arxiv"
    return "web"


# ---------- Web ----------
def ingest_web(fetcher: Fetcher, url: str) -> IngestedDocument:
    res = fetcher.get(url, headers={"Accept": "text/html,application/xhtml+xml,text/plain,application/pdf;q=0.8"}, use_robots=True)
    if res.status_code >= 400:
        raise IngestError(f"Remote server returned HTTP {res.status_code}", {"url": res.url})
    ct = res.content_type
    if ct == "application/pdf" or parsers.is_pdf(res.content):
        title, text = parsers.parse_pdf(res.content)
    elif ct in ("text/html", "application/xhtml+xml", ""):
        title, text = parsers.parse_html(res.text)
    elif ct.startswith("text/"):
        title, text = "", res.text
    else:
        raise IngestError(f"Unsupported content type '{ct}'")
    return IngestedDocument(
        kind="web",
        uri=res.url,
        title=title or urlsplit(res.url).hostname or res.url,
        text=text,
        metadata={"content_type": ct, "fetched_url": res.url},
    )


# ---------- GitHub ----------
def parse_github_repo(value: str) -> tuple[str, str]:
    m = _GH_REPO.match(value.strip())
    if not m:
        raise IngestError("Not a valid GitHub repository reference (expected owner/repo or a github.com URL)")
    return m.group(1), m.group(2)


def _gh_headers(accept: str) -> dict[str, str]:
    h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    token = get_settings().github_token
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _gh_check(res, what: str) -> None:
    remaining = res.headers.get("x-ratelimit-remaining")
    if res.status_code in (403, 429) and (remaining == "0" or res.status_code == 429 or "retry-after" in res.headers):
        reset = res.headers.get("x-ratelimit-reset")
        when = datetime.fromtimestamp(int(reset), timezone.utc).isoformat() if reset and reset.isdigit() else None
        hint = "" if get_settings().github_token else " Set GITHUB_TOKEN to raise the limit."
        raise UpstreamRateLimited(f"GitHub API rate limit reached.{hint}", {"reset_at": when})
    if res.status_code == 401:
        raise UpstreamError("GitHub rejected the configured GITHUB_TOKEN")
    if res.status_code == 404:
        raise IngestError(f"{what} not found on GitHub (or it is private)")
    if res.status_code >= 400:
        raise UpstreamError(f"GitHub API returned HTTP {res.status_code} for {what}")


def ingest_github(fetcher: Fetcher, ref: str) -> IngestedDocument:
    owner, repo = parse_github_repo(ref)
    base = get_settings().github_api_base.rstrip("/")
    repo_url = f"{base}/repos/{quote(owner)}/{quote(repo)}"
    res = fetcher.get(repo_url, headers=_gh_headers("application/vnd.github+json"), check_public=False)
    _gh_check(res, f"Repository {owner}/{repo}")
    try:
        info = json.loads(res.content)
    except ValueError as e:
        raise UpstreamError("GitHub returned invalid JSON") from e

    readme = ""
    rres = fetcher.get(f"{repo_url}/readme", headers=_gh_headers("application/vnd.github.raw+json"), check_public=False)
    if rres.status_code != 404:
        _gh_check(rres, "README")
        readme = rres.text[:README_CAP]

    full_name = info.get("full_name") or f"{owner}/{repo}"
    topics = info.get("topics") or []
    lines = [f"# {full_name}", ""]
    if info.get("description"):
        lines += [info["description"], ""]
    if topics:
        lines += [f"Topics: {', '.join(topics)}", ""]
    if info.get("homepage"):
        lines += [f"Homepage: {info['homepage']}", ""]
    if readme:
        lines += ["## README", "", readme]
    text = "\n".join(lines)

    metadata = {
        "full_name": full_name,
        "description": info.get("description"),
        "stars": info.get("stargazers_count"),
        "forks": info.get("forks_count"),
        "open_issues": info.get("open_issues_count"),
        "language": info.get("language"),
        "license": (info.get("license") or {}).get("spdx_id"),
        "topics": topics,
        "archived": info.get("archived"),
        "fork": info.get("fork"),
        "pushed_at": info.get("pushed_at"),
        "created_at": info.get("created_at"),
        "default_branch": info.get("default_branch"),
        "homepage": info.get("homepage"),
        "has_readme": bool(readme),
        "api_fetched_at": datetime.now(timezone.utc).isoformat(),
        "authenticated": bool(get_settings().github_token),
    }
    return IngestedDocument(
        kind="github", uri=info.get("html_url") or f"https://github.com/{full_name}", title=full_name, text=text, metadata=metadata
    )


# ---------- arXiv ----------
def parse_arxiv_id(value: str) -> str:
    v = value.strip()
    if v.startswith("http"):
        parts = urlsplit(v)
        segs = [s for s in parts.path.split("/") if s]
        if len(segs) < 2 or segs[0] not in ("abs", "pdf"):
            raise IngestError("Not an arXiv abs/pdf URL")
        v = "/".join(segs[1:])
        v = v.removesuffix(".pdf")
    v = re.sub(r"^arxiv:", "", v, flags=re.I)
    base = re.sub(r"v\d+$", "", v)
    if not (re.fullmatch(_ARXIV_NEW, base) or re.fullmatch(_ARXIV_OLD, base)):
        raise IngestError("Not a valid arXiv identifier")
    return base


def ingest_arxiv(fetcher: Fetcher, ref: str) -> IngestedDocument:
    aid = parse_arxiv_id(ref)
    res = fetcher.get(f"https://export.arxiv.org/api/query?id_list={quote(aid)}", check_public=True)
    if res.status_code >= 400:
        raise UpstreamError(f"arXiv API returned HTTP {res.status_code}")
    try:
        root = ET.fromstring(res.content)
    except Exception as e:
        raise UpstreamError("arXiv returned invalid XML") from e
    entry = root.find("a:entry", _NS)
    title_el = entry.find("a:title", _NS) if entry is not None else None
    summary_el = entry.find("a:summary", _NS) if entry is not None else None
    if entry is None or title_el is None or summary_el is None or (title_el.text or "").strip() == "Error":
        raise IngestError(f"arXiv paper {aid} not found")
    title = " ".join((title_el.text or "").split())
    abstract = " ".join((summary_el.text or "").split())
    authors = [(a.findtext("a:name", default="", namespaces=_NS) or "").strip() for a in entry.findall("a:author", _NS)]
    cats = [c.get("term") for c in entry.findall("a:category", _NS) if c.get("term")]
    text = f"{title}\n\nAuthors: {', '.join(authors)}\n\nAbstract: {abstract}"
    return IngestedDocument(
        kind="paper",
        uri=f"https://arxiv.org/abs/{aid}",
        title=title,
        text=text,
        metadata={
            "arxiv_id": aid,
            "authors": authors,
            "categories": cats,
            "published": entry.findtext("a:published", namespaces=_NS),
            "updated": entry.findtext("a:updated", namespaces=_NS),
            "content_scope": "title_and_abstract_only",
            "peer_review": "unknown",
        },
    )


# ---------- dispatcher ----------
def ingest_url(fetcher: Fetcher, url: str) -> IngestedDocument:
    kind = classify_url(url)
    if kind == "github":
        return ingest_github(fetcher, url)
    if kind == "arxiv":
        return ingest_arxiv(fetcher, url)
    return ingest_web(fetcher, url)
