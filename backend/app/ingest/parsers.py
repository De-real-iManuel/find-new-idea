"""Turn raw bytes into text: HTML, PDF, plain text."""
import io

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.core.errors import IngestError

MAX_PDF_PAGES = 500
_DROP_TAGS = ["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "iframe"]


def parse_html(html: str) -> tuple[str, str]:
    """Return (title, text)."""
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "") or ""
    for tag in soup(_DROP_TAGS):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    text = root.get_text("\n")
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else ""
    return title[:500], text


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def parse_pdf(data: bytes) -> tuple[str, str]:
    """Return (title, text). Raises IngestError for unreadable, encrypted or image-only PDFs."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IngestError("PDF is encrypted")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise IngestError(f"PDF has more than {MAX_PDF_PAGES} pages")
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
        title = ""
        if reader.metadata and reader.metadata.title:
            title = str(reader.metadata.title)
    except IngestError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as e:
        raise IngestError("Could not read PDF") from e
    text = "\n\n".join(p for p in pages if p)
    if not text.strip():
        raise IngestError("PDF contains no extractable text (it may be scanned images; OCR is not supported)")
    return title[:500], text


def parse_plain(data: bytes) -> str:
    if b"\x00" in data[:8192]:
        raise IngestError("File looks binary, not text")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")
