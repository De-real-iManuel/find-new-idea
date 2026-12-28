"""Persist ingested documents with deduplication, chunking and quality assessment."""
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import IngestError, NotFoundError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.db.models import Chunk, Source, Subnet
from app.ingest.documents import IngestedDocument
from app.ingest.quality import assess_quality
from app.ingest.text import chunk_text, content_hash, normalize_text, normalize_uri

log = get_logger(__name__)
MIN_TEXT_CHARS = 20
IngestStatus = Literal["created", "updated", "unchanged", "duplicate"]


@dataclass
class IngestOutcome:
    source: Source
    status: IngestStatus
    duplicate_of_uri: str | None = None


def _apply(source: Source, doc: IngestedDocument, text: str, digest: str, nuri: str | None) -> None:
    q = assess_quality(doc.kind, text, doc.metadata, doc.uri)
    source.kind = doc.kind
    source.uri = doc.uri
    source.normalized_uri = nuri
    source.title = (doc.title or "").strip()[:500]
    source.content_hash = digest
    source.raw_text = text
    source.source_metadata = doc.metadata
    source.fetched_at = utcnow()
    source.quality_tier, source.quality_score = q.tier, q.score
    source.confidence_label, source.quality_rationale = q.label, q.rationale


def _set_chunks(db: Session, source: Source, text: str) -> None:
    if source.chunks:
        source.chunks.clear()
        db.flush()  # delete old rows before inserting new ones (unique source_id+idx)
    source.chunks = [Chunk(idx=c.idx, start=c.start, end=c.end, text=c.text) for c in chunk_text(text)]


def ingest_document(db: Session, doc: IngestedDocument, subnet_id: int | None = None) -> IngestOutcome:
    if subnet_id is not None and db.get(Subnet, subnet_id) is None:
        raise NotFoundError(f"Subnet {subnet_id} not found")
    text = normalize_text(doc.text)
    if len(text) < MIN_TEXT_CHARS:
        raise IngestError("No usable text content was found")
    digest = content_hash(text)
    nuri = normalize_uri(doc.uri) if doc.uri else None

    for attempt in range(2):
        by_uri = db.scalar(select(Source).where(Source.normalized_uri == nuri)) if nuri else None
        by_hash = db.scalar(select(Source).where(Source.content_hash == digest))
        try:
            if by_uri is not None:
                changed = by_uri.content_hash != digest
                if changed and by_hash is not None and by_hash.id != by_uri.id:
                    # New content already stored under another source: keep the existing record untouched.
                    return IngestOutcome(by_hash, "duplicate", by_hash.uri)
                _apply(by_uri, doc, text, digest, nuri)
                if changed:
                    _set_chunks(db, by_uri, text)
                if subnet_id is not None and by_uri.subnet_id is None:
                    by_uri.subnet_id = subnet_id
                db.commit()
                return IngestOutcome(by_uri, "updated" if changed else "unchanged")
            if by_hash is not None:
                if subnet_id is not None and by_hash.subnet_id is None:
                    by_hash.subnet_id = subnet_id
                    db.commit()
                return IngestOutcome(by_hash, "duplicate", by_hash.uri)
            source = Source(subnet_id=subnet_id)
            _apply(source, doc, text, digest, nuri)
            _set_chunks(db, source, text)
            db.add(source)
            db.commit()
            log.info("source_ingested", extra={"source_id": source.id, "kind": doc.kind, "chunks": len(source.chunks)})
            return IngestOutcome(source, "created")
        except IntegrityError:
            db.rollback()  # concurrent insert; retry once as a lookup
            if attempt == 1:
                raise
    raise AssertionError("unreachable")
