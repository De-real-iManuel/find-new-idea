from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(max_length=20_000)]


class SubnetCreate(BaseModel):
    name: Name
    netuid: int | None = Field(default=None, ge=0, le=65535)
    description: LongText = ""
    incentive_notes: LongText = ""
    focus_notes: LongText = ""


class SubnetUpdate(BaseModel):
    name: Name | None = None
    netuid: int | None = Field(default=None, ge=0, le=65535)
    description: LongText | None = None
    incentive_notes: LongText | None = None
    focus_notes: LongText | None = None


class SubnetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    netuid: int | None
    description: str
    incentive_notes: str
    focus_notes: str
    created_at: datetime
    updated_at: datetime


ConfidenceLabel = Literal["high", "medium", "low"]
SourceKind = Literal["web", "github", "paper", "upload_pdf", "upload_text", "note", "telegram_thread"]


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    subnet_id: int | None
    kind: SourceKind
    uri: str | None
    title: str
    content_hash: str
    source_metadata: dict
    fetched_at: datetime
    quality_tier: str
    quality_score: int
    confidence_label: ConfidenceLabel
    quality_rationale: list[str]
    char_count: int
    chunk_count: int


class SourceDetail(SourceOut):
    raw_text: str


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    idx: int
    start: int
    end: int
    text: str


class IngestResult(BaseModel):
    status: Literal["created", "updated", "unchanged", "duplicate"]
    duplicate_of_uri: str | None = None
    source: SourceOut


class IngestUrlIn(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=2000)]
    subnet_id: int | None = None


class IngestGithubIn(BaseModel):
    repo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
    subnet_id: int | None = None


class IngestArxivIn(BaseModel):
    paper: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=300)]
    subnet_id: int | None = None


class IngestNoteIn(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=500_000)]
    subnet_id: int | None = None
