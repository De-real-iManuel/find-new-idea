import io

import pytest
from fastapi.testclient import TestClient

from app.core import security


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FNI_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("FNI_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("FNI_RATE_LIMIT_DEFAULT_RPS", "1000")
    monkeypatch.setenv("FNI_RATE_LIMIT_GITHUB_RPS", "1000")
    monkeypatch.setenv("FNI_RATE_LIMIT_BURST", "1000")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("FNI_API_TOKEN", raising=False)
    _reset(monkeypatch)
    # Hostnames resolve to a public address unless a test overrides it.
    monkeypatch.setattr(security, "resolve_host", lambda host: ["93.184.216.34"])
    from app.main import create_app

    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c
    _reset(monkeypatch)


def _reset(monkeypatch):
    from app.core.config import get_settings
    from app.db import session
    from app.ingest.fetcher import get_fetcher

    from app.llm.factory import get_llm

    for fn in (get_settings, session.get_engine, session.get_sessionmaker, get_fetcher, get_llm):
        fn.cache_clear()


def make_pdf(text: str) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for line in text.split("\n"):
        c.drawString(50, y, line)
        y -= 16
    c.save()
    return buf.getvalue()
