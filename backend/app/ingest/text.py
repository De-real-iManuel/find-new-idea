import hashlib
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 150
MIN_BREAK = 400


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_TRACKING = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref_src")


def normalize_uri(uri: str) -> str:
    parts = urlsplit(uri.strip())
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith(_TRACKING))
    path = parts.path.rstrip("/") or ""
    netloc = (parts.hostname or "").lower()
    if parts.port and parts.port not in (80, 443):
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme.lower(), netloc, path, urlencode(query), ""))


@dataclass(frozen=True)
class ChunkSpan:
    idx: int
    start: int
    end: int
    text: str


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[ChunkSpan]:
    """Split into overlapping chunks. Each chunk is exactly text[start:end], so quotes can be verified against it."""
    spans: list[ChunkSpan] = []
    n, pos = len(text), 0
    while pos < n:
        end = min(pos + size, n)
        if end < n:
            window = text[pos:end]
            for sep in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(sep, MIN_BREAK)
                if cut != -1:
                    end = pos + cut + len(sep)
                    break
        piece = text[pos:end]
        if piece.strip():
            spans.append(ChunkSpan(len(spans), pos, end, piece))
        if end >= n:
            break
        pos = max(end - overlap, pos + 1)
    return spans
