"""Validated shape of LLM extraction output. Anything that does not fit is dropped, not guessed."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ClaimKind = Literal["problem_claimed", "capability", "limitation", "open_question", "dependency", "weakness"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]


class ExtractedClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: ClaimKind
    text: Long
    quote: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)] | None = None


class ExtractedProject(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: Short
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)] = ""
    founders: list[Short] = Field(default_factory=list, max_length=10)
    approaches: list[Short] = Field(default_factory=list, max_length=15)
    subnet_tracks: list[Short] = Field(default_factory=list, max_length=10)
    urls: list[Annotated[str, StringConstraints(max_length=500)]] = Field(default_factory=list, max_length=10)
    claims: list[ExtractedClaim] = Field(default_factory=list, max_length=40)


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    projects: list[ExtractedProject] = Field(default_factory=list, max_length=40)
