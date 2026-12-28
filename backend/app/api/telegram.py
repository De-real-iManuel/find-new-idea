from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ConflictError, IngestError, NotFoundError, PayloadTooLarge
from app.db.base import utcnow
from app.db.models import Participant, Source, TgMessage
from app.db.session import get_db
from app.telegram import store
from app.telegram.export_parser import parse_export

router = APIRouter(prefix="/telegram", tags=["telegram"])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ParticipantIn(BaseModel):
    display_name: Name
    aliases: list[Name] = Field(default_factory=list, max_length=20)
    telegram_user_id: int | None = None
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    consent_text: Annotated[str, StringConstraints(max_length=5000)] | None = None
    # Only research use is supported. Model training is deliberately not an accepted scope.
    scope: Literal["research_analysis"] = "research_analysis"


class ParticipantPatch(BaseModel):
    aliases: list[Name] | None = Field(default=None, max_length=20)
    telegram_user_id: int | None = None
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    consent_text: Annotated[str, StringConstraints(max_length=5000)] | None = None


class ParticipantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    display_name: str
    aliases: list[str]
    telegram_user_id: int | None
    username: str | None
    consent_status: str
    consent_text: str
    consent_recorded_at: datetime
    scope: str
    revoked_at: datetime | None
    revoked: bool
    identity_method: str


def _p_out(p: Participant) -> ParticipantOut:
    return ParticipantOut(
        **{k: getattr(p, k) for k in ParticipantOut.model_fields if k not in ("revoked", "identity_method")},
        revoked=p.revoked_at is not None,
        identity_method="telegram_user_id" if p.telegram_user_id else "display_name",
    )


def _get_p(db: Session, pid: int) -> Participant:
    p = db.get(Participant, pid)
    if p is None:
        raise NotFoundError(f"Participant {pid} not found")
    return p


@router.get("/participants", response_model=list[ParticipantOut])
def list_participants(db: Session = Depends(get_db)):
    return [_p_out(p) for p in db.scalars(select(Participant).order_by(Participant.id))]


@router.post("/participants", response_model=ParticipantOut, status_code=201)
def add_participant(body: ParticipantIn, db: Session = Depends(get_db)):
    from app.telegram.participants import ASSUMED_TEXT

    p = Participant(display_name=body.display_name, aliases=body.aliases, telegram_user_id=body.telegram_user_id,
                    username=body.username, scope=body.scope,
                    consent_status="documented" if body.consent_text else "assumed_by_operator",
                    consent_text=body.consent_text or ASSUMED_TEXT)
    db.add(p)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise ConflictError("A participant with this name or Telegram ID already exists") from e
    return _p_out(p)


@router.patch("/participants/{pid}", response_model=ParticipantOut)
def update_participant(pid: int, body: ParticipantPatch, db: Session = Depends(get_db)):
    p = _get_p(db, pid)
    data = body.model_dump(exclude_unset=True)
    if data.get("consent_text"):
        p.consent_status, p.consent_recorded_at = "documented", utcnow()
    for k, v in data.items():
        if v is not None:
            setattr(p, k, v)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise ConflictError("Telegram ID already used by another participant") from e
    return _p_out(p)


@router.post("/participants/{pid}/revoke")
def revoke_participant(pid: int, db: Session = Depends(get_db)):
    """Stop collecting this participant and delete their stored messages."""
    p = _get_p(db, pid)
    if p.revoked_at is None:
        p.revoked_at = utcnow()
        db.commit()
    return {"participant": _p_out(p), "purged": store.purge_participant(db, pid)}


class ImportOut(BaseModel):
    chat_title: str
    parsed: int
    new: int
    existing: int
    edited: int
    skipped_revoked: int
    participant_messages: int
    threads_built: int
    threads_skipped_short: int
    expires_at: datetime
    errors: list[str]


@router.post("/import", response_model=ImportOut, status_code=201)
def import_export(file: UploadFile = File(...), subnet_id: int | None = Form(default=None),
                  chat_title: str | None = Form(default=None), db: Session = Depends(get_db)):
    """Import a Telegram Desktop HTML export (messages.html). The file is parsed in memory and not kept."""
    s = get_settings()
    data = file.file.read(s.max_export_bytes + 1)
    if len(data) > s.max_export_bytes:
        raise PayloadTooLarge(f"Export exceeds {s.max_export_bytes} bytes")
    if subnet_id is not None:
        from app.db.models import Subnet
        if db.get(Subnet, subnet_id) is None:
            raise NotFoundError(f"Subnet {subnet_id} not found")
    parsed = parse_export(data.decode("utf-8", errors="replace"), s.telegram_redact_wallet_addresses)
    st = store.import_export(db, parsed, subnet_id, file.filename or "", chat_title)
    return ImportOut(chat_title=chat_title or parsed.chat_title, **{k: getattr(st, k) for k in ImportOut.model_fields if k != "chat_title"})


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    tg_message_id: int
    sent_at: datetime
    author_name: str
    participant_id: int | None
    identity_method: str
    text: str
    links: list[str]
    mentions: list[str]
    attachments: list[dict]
    reply_to_id: int | None
    thread_root_id: int | None
    source_id: int | None
    src_start: int | None
    src_end: int | None
    expires_at: datetime


@router.get("/messages", response_model=list[MessageOut])
def list_messages(source_id: int | None = None, participant_id: int | None = None, thread_root_id: int | None = None,
                  only_participants: bool = False, limit: int = Query(default=100, ge=1, le=500),
                  offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    q = select(TgMessage).order_by(TgMessage.sent_at, TgMessage.tg_message_id).limit(limit).offset(offset)
    if source_id is not None:
        q = q.where(TgMessage.source_id == source_id)
    if participant_id is not None:
        q = q.where(TgMessage.participant_id == participant_id)
    if thread_root_id is not None:
        q = q.where(TgMessage.thread_root_id == thread_root_id)
    if only_participants:
        q = q.where(TgMessage.participant_id.is_not(None))
    return list(db.scalars(q))


@router.get("/provenance")
def provenance(source_id: int, start: int = Query(ge=0), end: int = Query(ge=0), db: Session = Depends(get_db)):
    """Map a character range of a thread source (e.g. a chunk or quote) to the messages it covers."""
    if db.get(Source, source_id) is None:
        raise NotFoundError(f"Source {source_id} not found")
    msgs = db.scalars(select(TgMessage).where(
        TgMessage.source_id == source_id, TgMessage.src_start < end, TgMessage.src_end > start).order_by(TgMessage.sent_at))
    return [{"tg_message_id": m.tg_message_id, "author_name": m.author_name, "participant_id": m.participant_id,
             "sent_at": m.sent_at} for m in msgs]


@router.get("/status")
def status(db: Session = Depends(get_db)):
    s = get_settings()
    total = db.scalar(select(func.count()).select_from(TgMessage)) or 0
    oldest = db.scalar(select(func.min(TgMessage.expires_at)))
    return {"retention_days": s.telegram_retention_days, "messages": total, "next_expiry": oldest,
            "wallet_address_redaction": s.telegram_redact_wallet_addresses, "live_collection": "not implemented"}


@router.post("/purge")
def purge(db: Session = Depends(get_db)):
    return store.purge_expired(db)
