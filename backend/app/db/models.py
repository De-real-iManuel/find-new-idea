from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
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
