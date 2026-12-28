from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow


class Subnet(Base):
    """Editable target-subnet profile. Every field except name is optional so work can start before a subnet is chosen."""

    __tablename__ = "subnet"

    id: Mapped[int] = mapped_column(primary_key=True)
    netuid: Mapped[int | None] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    incentive_notes: Mapped[str] = mapped_column(Text, default="")
    focus_notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    sources: Mapped[list["Source"]] = relationship(back_populates="subnet")


class Source(Base):
    __tablename__ = "source"
    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_source_content_hash"),
        UniqueConstraint("normalized_uri", name="uq_source_normalized_uri"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    subnet_id: Mapped[int | None] = mapped_column(ForeignKey("subnet.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)  # web|github|paper|upload_pdf|upload_text|note
    uri: Mapped[str | None] = mapped_column(String(2000))
    normalized_uri: Mapped[str | None] = mapped_column(String(2000))
    title: Mapped[str] = mapped_column(String(500), default="")
    content_hash: Mapped[str] = mapped_column(String(64))
    raw_text: Mapped[str] = mapped_column(Text)
    # Facts reported by the source's own API (e.g. GitHub stars). Stored with fetched_at; never inferred.
    source_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    # Source-quality assessment (deterministic, explainable). Rates the source, not the truth of its claims.
    quality_tier: Mapped[str] = mapped_column(String(32), default="unrated")
    quality_score: Mapped[int] = mapped_column(Integer, default=0)
    confidence_label: Mapped[str] = mapped_column(String(16), default="low")  # high|medium|low
    quality_rationale: Mapped[list] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    subnet: Mapped[Subnet | None] = relationship(back_populates="sources")
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="source", cascade="all, delete-orphan", order_by="Chunk.idx"
    )


class Chunk(Base):
    __tablename__ = "chunk"
    __table_args__ = (UniqueConstraint("source_id", "idx", name="uq_chunk_source_idx"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("source.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    start: Mapped[int] = mapped_column(Integer)  # char offsets into Source.raw_text
    end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)

    source: Mapped[Source] = relationship(back_populates="chunks")


class Participant(Base):
    """Registry of group contributors whose messages are flagged for research focus.

    Identity is by display name unless a Telegram user ID is recorded (exports contain no IDs).
    Consent is recorded as assumed by the operator unless documented text is supplied.
    """

    __tablename__ = "participant"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), unique=True)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(100))
    consent_status: Mapped[str] = mapped_column(String(32), default="assumed_by_operator")  # or documented
    consent_text: Mapped[str] = mapped_column(Text, default="")
    consent_recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    scope: Mapped[str] = mapped_column(String(32), default="research_analysis")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TgImport(Base):
    """Metadata about one imported export file. The file itself is never stored."""

    __tablename__ = "tg_import"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_key: Mapped[str] = mapped_column(String(200), index=True)
    chat_title: Mapped[str] = mapped_column(String(500))
    subnet_id: Mapped[int | None] = mapped_column(ForeignKey("subnet.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(300), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)


class TgMessage(Base):
    __tablename__ = "tg_message"
    __table_args__ = (
        UniqueConstraint("chat_key", "tg_message_id", name="uq_tg_message_chat_msg"),
        Index("ix_tg_message_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_key: Mapped[str] = mapped_column(String(200))
    tg_message_id: Mapped[int] = mapped_column(Integer)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    author_name: Mapped[str] = mapped_column(String(300))
    author_key: Mapped[str] = mapped_column(String(300), index=True)
    participant_id: Mapped[int | None] = mapped_column(ForeignKey("participant.id", ondelete="SET NULL"), index=True)
    identity_method: Mapped[str] = mapped_column(String(32), default="display_name")
    text: Mapped[str] = mapped_column(Text, default="")
    links: Mapped[list] = mapped_column(JSON, default=list)
    mentions: Mapped[list] = mapped_column(JSON, default=list)
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    reply_to_id: Mapped[int | None] = mapped_column(Integer)
    thread_root_id: Mapped[int | None] = mapped_column(Integer, index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("source.id", ondelete="SET NULL"), index=True)
    src_start: Mapped[int | None] = mapped_column(Integer)  # char range inside Source.raw_text
    src_end: Mapped[int | None] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
