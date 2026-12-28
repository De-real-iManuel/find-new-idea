from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Claim, Project, Source
from app.db.session import get_db
from app.llm.base import LLMProvider
from app.llm.factory import get_llm
from app.research.extract import extract_source

router = APIRouter(prefix="/research", tags=["research"])
Epistemic = Literal["verified", "claim", "inference", "hypothesis"]


class ExtractIn(BaseModel):
    source_ids: list[int] | None = Field(default=None, max_length=200)
    subnet_id: int | None = None
    force: bool = False


@router.post("/extract")
def run_extraction(body: ExtractIn, db: Session = Depends(get_db), llm: LLMProvider = Depends(get_llm)):
    """Extract projects and claims from sources. Omit source_ids to process every source."""
    q = select(Source).order_by(Source.id)
    if body.source_ids is not None:
        q = q.where(Source.id.in_(body.source_ids))
        missing = set(body.source_ids) - {s.id for s in db.scalars(q)}
        if missing:
            raise NotFoundError(f"Sources not found: {sorted(missing)}")
    results = [extract_source(db, s, llm, body.subnet_id, body.force) for s in db.scalars(q).all()]
    return {"provider": f"{llm.name}:{llm.model}", "results": [r.__dict__ for r in results]}


def _evidence_out(e) -> dict:
    return {"id": e.id, "type": e.evidence_type, "source_id": e.source_id, "chunk_id": e.chunk_id, "start": e.start,
            "end": e.end, "quote": e.quote, "message_ids": e.message_ids,
            "status": "ok" if e.source_id is not None else "evidence_expired"}


def _claim_out(c: Claim) -> dict:
    return {"id": c.id, "project_id": c.project_id, "kind": c.kind, "text": c.text, "epistemic": c.epistemic,
            "extractor": c.extractor, "evidence": [_evidence_out(e) for e in c.evidence],
            "supported": any(e.source_id is not None for e in c.evidence)}


def _project_out(p: Project, claims: bool) -> dict:
    d = {"id": p.id, "name": p.name, "summary": p.summary, "urls": p.urls, "founders": p.founders,
         "approaches": p.approaches, "tracks": p.tracks, "subnet_id": p.subnet_id, "claim_count": len(p.claims)}
    if claims:
        d["claims"] = [_claim_out(c) for c in p.claims]
    return d


@router.get("/projects")
def list_projects(subnet_id: int | None = None, q: str | None = Query(default=None, max_length=100),
                  limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    stmt = select(Project).order_by(Project.id).limit(limit).offset(offset)
    if subnet_id is not None:
        stmt = stmt.where(Project.subnet_id == subnet_id)
    if q:
        stmt = stmt.where(func.lower(Project.name).contains(q.lower()))
    return [_project_out(p, False) for p in db.scalars(stmt)]


@router.get("/projects/{pid}")
def get_project(pid: int, db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if p is None:
        raise NotFoundError(f"Project {pid} not found")
    return _project_out(p, True)


@router.get("/claims")
def list_claims(epistemic: Epistemic | None = None, kind: str | None = None, project_id: int | None = None,
                limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    stmt = select(Claim).order_by(Claim.id).limit(limit).offset(offset)
    if epistemic:
        stmt = stmt.where(Claim.epistemic == epistemic)
    if kind:
        stmt = stmt.where(Claim.kind == kind)
    if project_id is not None:
        stmt = stmt.where(Claim.project_id == project_id)
    return [_claim_out(c) for c in db.scalars(stmt)]
