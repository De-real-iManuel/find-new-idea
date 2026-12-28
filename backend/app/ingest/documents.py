from dataclasses import dataclass, field


@dataclass
class IngestedDocument:
    kind: str  # web|github|paper|upload_pdf|upload_text|note
    text: str
    title: str = ""
    uri: str | None = None
    metadata: dict = field(default_factory=dict)
