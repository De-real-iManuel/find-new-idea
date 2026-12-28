from pathlib import PurePath

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.schemas import (
    ChunkOut,
    IngestArxivIn,
    IngestGithubIn,
    IngestNoteIn,
    IngestResult,
    IngestUrlIn,
    SourceDetail,
    SourceKind,
    SourceOut,
)
from app.core.config import get_settings
from app.core.errors import IngestError, NotFoundError, PayloadTooLarge
from app.db.models import Chunk, Source
from app.db.session import get_db
from app.ingest import connectors, parsers
from app.ingest.documents import IngestedDocument
from app.ingest.fetcher import Fetcher, get_fetcher
from app.ingest.service import IngestOutcome, ingest_document

router = APIRouter(prefix="/sources", tags=["sources"])
TEXT_EXTS = {".txt", ".md", ".markdown", ".text", ".rst"}


def _out(db: Session, s: Source, detail: bool = False):
    count = db.scalar(select(func.count()).select_from(Chunk).where(Chunk.source_id == s.id)) or 0
    data = {c: getattr(s, c) for c in SourceOut.model_fields if c not in ("char_count", "chunk_count")}
    data.update(char_count=len(s.raw_text), chunk_count=count)
    if detail:
        return SourceDetail(**data, raw_text=s.raw_text)
    return SourceOut(**data)


def _result(db: Session, o: IngestOutcome, response: Response) -> IngestResult:
    response.status_code = 201 if o.status == "created" else 200
    return IngestResult(status=o.status, duplicate_of_uri=o.duplicate_of_uri, source=_out(db, o.source))


@router.post("/url", response_model=IngestResult, status_code=201)
def ingest_url(body: IngestUrlIn, response: Response, db: Session = Depends(get_db), fetcher: Fetcher = Depends(get_fetcher)):
    """Ingest any public URL. github.com/owner/repo and arxiv.org/abs|pdf URLs use their dedicated connectors."""
    doc = connectors.ingest_url(fetcher, body.url)
    return _result(db, ingest_document(db, doc, body.subnet_id), response)


@router.post("/github", response_model=IngestResult, status_code=201)
def ingest_github(body: IngestGithubIn, response: Response, db: Session = Depends(get_db), fetcher: Fetcher = Depends(get_fetcher)):
    doc = connectors.ingest_github(fetcher, body.repo)
    return _result(db, ingest_document(db, doc, body.subnet_id), response)


@router.post("/arxiv", response_model=IngestResult, status_code=201)
def ingest_arxiv(body: IngestArxivIn, response: Response, db: Session = Depends(get_db), fetcher: Fetcher = Depends(get_fetcher)):
    doc = connectors.ingest_arxiv(fetcher, body.paper)
    return _result(db, ingest_document(db, doc, body.subnet_id), response)


@router.post("/note", response_model=IngestResult, status_code=201)
def ingest_note(body: IngestNoteIn, response: Response, db: Session = Depends(get_db)):
    """Voluntarily submitted research text (pasted by the user)."""
    doc = IngestedDocument(kind="note", title=body.title, text=body.text)
    return _result(db, ingest_document(db, doc, body.subnet_id), response)


@router.post("/upload", response_model=IngestResult, status_code=201)
def ingest_upload(
    response: Response,
    file: UploadFile = File(...),
    subnet_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
):
    limit = get_settings().max_upload_bytes
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLarge(f"Upload exceeds {limit} bytes")
    if not data:
        raise IngestError("Uploaded file is empty")
    name = PurePath(file.filename or "upload").name
    ext = PurePath(name).suffix.lower()
    if parsers.is_pdf(data):
        title, text = parsers.parse_pdf(data)
        doc = IngestedDocument(kind="upload_pdf", title=title or name, text=text, metadata={"filename": name})
    elif ext in TEXT_EXTS:
        doc = IngestedDocument(kind="upload_text", title=name, text=parsers.parse_plain(data), metadata={"filename": name})
    else:
        raise IngestError("Unsupported file type. Upload a PDF or a text/markdown file.", {"filename": name})
    return _result(db, ingest_document(db, doc, subnet_id), response)


@router.get("", response_model=list[SourceOut])
def list_sources(
    subnet_id: int | None = None,
    kind: SourceKind | None = None,
    confidence: str | None = Query(default=None, pattern="^(high|medium|low)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    q = select(Source).order_by(Source.id.desc()).limit(limit).offset(offset)
    if subnet_id is not None:
        q = q.where(Source.subnet_id == subnet_id)
    if kind:
        q = q.where(Source.kind == kind)
    if confidence:
        q = q.where(Source.confidence_label == confidence)
    return [_out(db, s) for s in db.scalars(q)]


def _get(db: Session, source_id: int) -> Source:
    s = db.get(Source, source_id)
    if s is None:
        raise NotFoundError(f"Source {source_id} not found")
    return s


@router.get("/{source_id}", response_model=SourceDetail)
def get_source(source_id: int, db: Session = Depends(get_db)):
    return _out(db, _get(db, source_id), detail=True)


@router.get("/{source_id}/chunks", response_model=list[ChunkOut])
def get_chunks(source_id: int, db: Session = Depends(get_db)):
    return _get(db, source_id).chunks


@router.delete("/{source_id}", status_code=204)
def delete_source(source_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, source_id))
    db.commit()
    return Response(status_code=204)
