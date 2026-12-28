"""Deterministic, explainable source-quality assessment.

This rates how reliable a *source* is as a basis for research. It does not verify that any
claim inside the source is true. Every adjustment is recorded in the rationale.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

CAVEAT = "Rates the source's reliability as evidence, not the truth of individual claims."


@dataclass
class QualityAssessment:
    tier: str
    score: int
    label: str  # high | medium | low
    rationale: list[str] = field(default_factory=list)


def label_for(score: int) -> str:
    return "high" if score >= 70 else "medium" if score >= 45 else "low"


def _age_days(iso: str | None, now: datetime) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() / 86400


def assess_quality(kind: str, text: str, metadata: dict, uri: str | None, now: datetime | None = None) -> QualityAssessment:
    now = now or datetime.now(timezone.utc)
    why: list[str] = []
    score = 0

    def add(points: int, reason: str) -> None:
        nonlocal score
        score += points
        why.append(f"{points:+d}: {reason}")

    if kind == "github":
        tier = "primary_technical"
        add(55, "public repository (primary technical artifact; content is the project's own description)")
        age = _age_days(metadata.get("pushed_at"), now)
        if age is None:
            add(0, "no last-push date available")
        elif age <= 365:
            add(15, "pushed within the last 12 months")
        elif age <= 3 * 365:
            add(5, "last push 1-3 years ago")
        else:
            add(-10, "last push more than 3 years ago (possibly abandoned)")
        if metadata.get("archived"):
            add(-15, "repository is archived")
        if metadata.get("license"):
            add(5, "declares a license")
        if metadata.get("fork"):
            add(-5, "is a fork; may not be the primary project")
        if len(text) >= 1500:
            add(5, "substantial README/description")
        elif len(text) < 300:
            add(-15, "very little descriptive content")
    elif kind == "paper":
        tier = "preprint"
        add(55, "arXiv record (preprint; peer-review status unknown)")
        if metadata.get("authors"):
            add(5, "named authors")
        add(-10, "only title and abstract were ingested, not the full paper")
    elif kind == "web":
        tier = "web_page"
        add(35, "public web page of unknown authority")
        host = (urlsplit(uri or "").hostname or "").lower()
        path = (urlsplit(uri or "").path or "").lower()
        if (uri or "").startswith("https://"):
            add(5, "served over https")
        if host.startswith("docs.") or "/docs" in path:
            add(10, "looks like technical documentation (URL heuristic)")
            tier = "documentation"
        if len(text) >= 1500:
            add(5, "substantial content")
        elif len(text) < 300:
            add(-15, "very little content extracted")
    elif kind in ("upload_pdf", "upload_text"):
        tier = "user_document"
        add(35, "user-provided document; provenance not verified by FNI")
        if len(text) >= 1500:
            add(5, "substantial content")
        elif len(text) < 300:
            add(-15, "very little content")
    elif kind == "telegram_thread":
        tier = "group_discussion"
        add(30, "group chat discussion; statements are unverified claims by their authors")
        if metadata.get("link_count", 0) > 0:
            add(5, "thread cites links that can be checked independently")
        if metadata.get("author_count", 0) >= 3:
            add(5, "several independent voices in the thread")
        if len(text) < 300:
            add(-10, "very little content")
    else:
        tier = "user_note"
        add(25, "user-written note; treated as unverified")
        if len(text) < 100:
            add(-10, "very short note")

    score = max(0, min(100, score))
    if kind == "telegram_thread":
        score = min(score, 59)  # chat claims never rate above 'medium'
    why.append(CAVEAT)
    return QualityAssessment(tier=tier, score=score, label=label_for(score), rationale=why)
