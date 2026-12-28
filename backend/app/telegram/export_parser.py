"""Parse Telegram Desktop 'Export chat history' HTML (messages*.html)."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from app.core.errors import IngestError

_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2}):(\d{2}) UTC([+-]\d{2}):(\d{2})")
_GOTO = re.compile(r"go_to_message(\d+)")
_MENTION = re.compile(r"^https?://t\.me/([A-Za-z0-9_]{4,})/?$")
# Substrate/SS58 addresses are public keys, irrelevant to research, and identifying: redact by default.
_SS58 = re.compile(r"\b5[1-9A-HJ-NP-Za-km-z]{46,47}\b")


@dataclass
class ParsedMessage:
    tg_id: int
    sent_at: datetime
    author: str
    text: str
    links: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    reply_to: int | None = None
    attachments: list[dict] = field(default_factory=list)


@dataclass
class ParsedExport:
    chat_title: str
    messages: list[ParsedMessage]


def norm_name(name: str) -> str:
    """Case/width-insensitive name key; ignores decoration such as a trailing ' -'."""
    n = unicodedata.normalize("NFKC", name).casefold()
    n = re.sub(r"[^\w\s]", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def chat_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm_name(title)).strip("-")[:100] or "chat"


def parse_date(title: str) -> datetime:
    m = _DATE.search(title or "")
    if not m:
        raise ValueError("no date")
    d, mo, y, h, mi, s, oh, om = m.groups()
    sign = -1 if oh.startswith("-") else 1
    tz = timezone(sign * timedelta(hours=abs(int(oh)), minutes=int(om)))
    return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=tz)


def redact(text: str) -> str:
    return _SS58.sub("[address-redacted]", text)


def parse_export(html: str, redact_addresses: bool = True) -> ParsedExport:
    soup = BeautifulSoup(html, "html.parser")
    history = soup.select_one("div.history")
    if history is None:
        raise IngestError("This does not look like a Telegram HTML export (no message history found)")
    title_el = soup.select_one("div.page_header div.text")
    title = " ".join(title_el.get_text().split()) if title_el else "Telegram chat"

    messages: list[ParsedMessage] = []
    last_author = ""
    for msg in history.find_all("div", class_="message", recursive=False):
        classes = msg.get("class", [])
        if "service" in classes or "default" not in classes:
            continue
        m = re.fullmatch(r"message(\d+)", msg.get("id", ""))
        body = msg.find("div", class_="body", recursive=False)
        if not m or body is None:
            continue
        date_el = body.find("div", class_="date", recursive=False)
        try:
            sent_at = parse_date(date_el.get("title", "") if date_el else "")
        except ValueError:
            continue
        name_el = body.find("div", class_="from_name", recursive=False)
        if name_el is not None:
            last_author = " ".join(name_el.get_text().split())
        if not last_author:
            continue

        reply_to = None
        reply_el = body.find("div", class_="reply_to", recursive=False)
        if reply_el is not None:
            a = reply_el.find("a", href=True)
            g = _GOTO.search(a["href"]) if a else None
            reply_to = int(g.group(1)) if g else None

        text, links, mentions = "", [], []
        text_el = body.find("div", class_="text", recursive=False)
        if text_el is not None:
            for a in text_el.find_all("a", href=True):
                href = a["href"].strip()
                if not href or href.startswith("#"):
                    continue
                mm = _MENTION.match(href)
                if mm and a.get_text().strip().startswith("@"):
                    mentions.append("@" + mm.group(1))
                elif href.startswith(("http://", "https://")) and href not in links:
                    links.append(href)
            for br in text_el.find_all("br"):
                br.replace_with("\n")
            text = text_el.get_text().strip()
        if redact_addresses:
            text = redact(text)

        attachments = []
        for media in body.select("div.media_wrap div.media"):
            t = media.select_one("div.title")
            st = media.select_one("div.status")
            attachments.append({
                "type": " ".join(t.get_text().split()) if t else "attachment",
                "detail": " ".join(st.get_text().split()) if st else "",
                "downloaded": False,
            })
        messages.append(ParsedMessage(int(m.group(1)), sent_at, last_author, text, links, mentions, reply_to, attachments))
    if not messages:
        raise IngestError("No chat messages found in this export")
    return ParsedExport(title, messages)
