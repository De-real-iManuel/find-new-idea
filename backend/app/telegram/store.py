"""Store imported chat messages, build thread sources via the M2 ingest pipeline, enforce retention."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.base import utcnow
from app.db.models import Source, TgImport, TgMessage
from app.ingest.documents import IngestedDocument
from app.ingest.service import ingest_document
from app.ingest.text import normalize_text
from app.telegram.export_parser import ParsedExport, norm_name, chat_key as make_chat_key
from app.telegram.participants import name_index

log = get_logger(__name__)
MIN_THREAD_CHARS = 40


@dataclass
class ImportStats:
    parsed: int = 0
    new: int = 0
    existing: int = 0
    edited: int = 0
    skipped_revoked: int = 0
    participant_messages: int = 0
    threads_built: int = 0
    threads_skipped_short: int = 0
    expires_at: datetime | None = None
    errors: list[str] = field(default_factory=list)


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; everything we store is UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def thread_uri(chat_key: str, root_id: int) -> str:
    return f"tgexport://{chat_key}/thread/{root_id}"


def _roots(msgs: list[TgMessage]) -> dict[int, int]:
    by_id = {m.tg_message_id: m for m in msgs}
    out: dict[int, int] = {}
    for m in msgs:
        cur, seen = m, {m.tg_message_id}
        while cur.reply_to_id in by_id and cur.reply_to_id not in seen:
            cur = by_id[cur.reply_to_id]
            seen.add(cur.tg_message_id)
        out[m.tg_message_id] = cur.tg_message_id
    return out


def _render_line(m: TgMessage) -> str:
    who = m.author_name + (" [participant]" if m.participant_id else "")
    body = m.text or " ".join(f"[{a.get('type', 'attachment')}]" for a in m.attachments) or "[empty]"
    reply = f" (reply to #{m.reply_to_id})" if m.reply_to_id else ""
    return f"#{m.tg_message_id} {m.sent_at.strftime('%Y-%m-%d %H:%M')} {who}{reply}: {body}"


def _latest_import(db: Session, chat_key: str) -> TgImport | None:
    return db.scalars(select(TgImport).where(TgImport.chat_key == chat_key).order_by(TgImport.id.desc())).first()


def rebuild_thread(db: Session, chat_key: str, root_id: int) -> str:
    """Rebuild (or delete) the thread's Source from stored messages. Returns built|skipped|deleted."""
    uri = thread_uri(chat_key, root_id)
    msgs = list(db.scalars(
        select(TgMessage).where(TgMessage.chat_key == chat_key, TgMessage.thread_root_id == root_id)
        .order_by(TgMessage.sent_at, TgMessage.tg_message_id)))
    existing = db.scalar(select(Source).where(Source.normalized_uri == uri))
    body_chars = sum(len(m.text) for m in msgs)
    if not msgs or body_chars < MIN_THREAD_CHARS:
        for m in msgs:
            m.source_id = m.src_start = m.src_end = None
        if existing is not None:
            db.delete(existing)
        db.commit()
        return "deleted" if existing is not None else "skipped"

    imp = _latest_import(db, chat_key)
    title = imp.chat_title if imp else chat_key
    lines = [_render_line(m) for m in msgs]
    text = f"Telegram discussion in {title} (thread starting at message #{root_id})\n\n" + "\n".join(lines)
    metadata = {
        "chat_key": chat_key, "thread_root_id": root_id, "message_ids": [m.tg_message_id for m in msgs],
        "author_count": len({m.author_key for m in msgs}), "link_count": sum(len(m.links) for m in msgs),
        "participants": sorted({m.author_name for m in msgs if m.participant_id}),
        "identity_method": "display_name", "retention_expires_at": min(_aware(m.expires_at) for m in msgs).isoformat(),
        "claims_unverified": True,
    }
    doc = IngestedDocument(kind="telegram_thread", text=text, title=f"{title}: thread #{root_id}", uri=uri, metadata=metadata)
    out = ingest_document(db, doc, imp.subnet_id if imp else None)
    if out.status == "duplicate":
        return "skipped"
    raw, cursor = out.source.raw_text, 0
    for m, line in zip(msgs, lines):
        piece = normalize_text(line)
        pos = raw.find(piece, cursor)
        m.source_id = out.source.id
        if pos == -1:
            m.src_start = m.src_end = None
        else:
            m.src_start, m.src_end, cursor = pos, pos + len(piece), pos + len(piece)
    db.commit()
    return "built"


def import_export(db: Session, parsed: ParsedExport, subnet_id: int | None, filename: str = "", title_override: str | None = None) -> ImportStats:
    s = get_settings()
    title = (title_override or parsed.chat_title).strip() or "Telegram chat"
    ckey = make_chat_key(title)
    now = utcnow()
    expires = now + timedelta(days=s.telegram_retention_days)
    stats = ImportStats(parsed=len(parsed.messages), expires_at=expires)
    active, revoked = name_index(db)
    existing = {m.tg_message_id: m for m in db.scalars(select(TgMessage).where(TgMessage.chat_key == ckey))}
    old_roots = {m.tg_message_id: m.thread_root_id for m in existing.values()}
    touched: set[int] = set()

    for pm in parsed.messages:
        key = norm_name(pm.author)
        if key in revoked and key not in active:
            stats.skipped_revoked += 1
            continue
        part = active.get(key)
        row = existing.get(pm.tg_id)
        if row is not None:
            stats.existing += 1
            if row.text != pm.text:  # edited message: update content, never extend retention
                row.text, row.links, row.mentions = pm.text, pm.links, pm.mentions
                stats.edited += 1
                touched.add(pm.tg_id)
            continue
        row = TgMessage(
            chat_key=ckey, tg_message_id=pm.tg_id, sent_at=pm.sent_at, author_name=pm.author, author_key=key,
            participant_id=part.id if part else None, text=pm.text, links=pm.links, mentions=pm.mentions,
            attachments=pm.attachments, reply_to_id=pm.reply_to, imported_at=now, expires_at=expires)
        db.add(row)
        existing[pm.tg_id] = row
        stats.new += 1
        stats.participant_messages += 1 if part else 0
        touched.add(pm.tg_id)
    db.add(TgImport(chat_key=ckey, chat_title=title, subnet_id=subnet_id, filename=filename[:300], stats={
        "parsed": stats.parsed, "new": stats.new, "existing": stats.existing, "skipped_revoked": stats.skipped_revoked}))
    db.flush()

    roots = _roots(list(existing.values()))
    affected: set[int] = set()
    for tg_id, m in existing.items():
        r = roots[tg_id]
        prev = old_roots.get(tg_id)
        if prev != r:
            affected.add(r)
            if prev is not None:
                affected.add(prev)
        m.thread_root_id = r
        if tg_id in touched:
            affected.add(r)
    db.commit()

    for root in sorted(affected):
        try:
            res = rebuild_thread(db, ckey, root)
        except Exception as e:  # one bad thread must not abort the import
            db.rollback()
            log.exception("thread_build_failed", extra={"root": root})
            stats.errors.append(f"thread {root}: {type(e).__name__}")
            continue
        if res == "built":
            stats.threads_built += 1
        elif res == "skipped":
            stats.threads_skipped_short += 1
    log.info("telegram_import", extra={"chat": ckey, "new": stats.new, "existing": stats.existing})
    return stats


def _rebuild_after_delete(db: Session, pairs: set[tuple[str, int]]) -> int:
    n = 0
    for ckey, root in pairs:
        rebuild_thread(db, ckey, root)
        n += 1
    return n


def purge_expired(db: Session, now: datetime | None = None) -> dict:
    """Delete messages past retention, then rebuild or delete the thread sources derived from them."""
    now = now or utcnow()
    expired = list(db.scalars(select(TgMessage).where(TgMessage.expires_at <= now)))
    pairs = {(m.chat_key, m.thread_root_id) for m in expired if m.thread_root_id is not None}
    db.execute(delete(TgMessage).where(TgMessage.expires_at <= now), execution_options={"synchronize_session": False})
    db.commit()
    rebuilt = _rebuild_after_delete(db, pairs)
    if expired:
        log.info("telegram_purge", extra={"messages": len(expired), "threads": rebuilt})
    return {"messages_deleted": len(expired), "threads_rebuilt": rebuilt}


def purge_participant(db: Session, participant_id: int) -> dict:
    msgs = list(db.scalars(select(TgMessage).where(TgMessage.participant_id == participant_id)))
    pairs = {(m.chat_key, m.thread_root_id) for m in msgs if m.thread_root_id is not None}
    db.execute(delete(TgMessage).where(TgMessage.participant_id == participant_id), execution_options={"synchronize_session": False})
    db.commit()
    return {"messages_deleted": len(msgs), "threads_rebuilt": _rebuild_after_delete(db, pairs)}
