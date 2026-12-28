from datetime import timedelta

from sqlalchemy import select

from app.db.base import utcnow
from app.db.models import Source, TgMessage
from app.db.session import get_sessionmaker
from app.telegram.export_parser import norm_name, parse_export

ADDR = "5" + "A" * 47  # synthetic, SS58-shaped


def msg(mid, author=None, text="", reply=None, day="02", clock="12:00:00", media=None, joined=False):
    cls = "message default clearfix" + (" joined" if joined or author is None else "")
    parts = [f'<div class="message {cls}" id="message{mid}"><div class="body">',
             f'<div class="pull_right date details" title="{day}.12.2026 {clock} UTC+01:00">x</div>']
    if author is not None:
        parts.append(f'<div class="from_name">\n{author}\n</div>')
    if reply:
        parts.append(f'<div class="reply_to details">In reply to <a href="#go_to_message{reply}" onclick="return GoToMessage({reply})">this message</a></div>')
    if text:
        parts.append(f'<div class="text">\n{text}\n</div>')
    if media:
        parts.append(f'<div class="media_wrap clearfix"><div class="media clearfix"><div class="body"><div class="title bold">{media}</div>'
                     '<div class="status details">6.7 KB</div></div></div></div>')
    parts.append("</div></div>")
    return "".join(parts)


def service(mid, text):
    return f'<div class="message service" id="message{mid}"><div class="body details">{text}</div></div>'


def export(*items, title="Test Hackathon"):
    return ('<html><body><div class="page_wrap"><div class="page_header"><div class="content"><div class="text bold">'
            f'\n{title}\n</div></div></div><div class="page_body chat_page"><div class="history">' + "".join(items) + "</div></div></div></body></html>")


LONGQ = "Is the checkpoint deadline still four o'clock UTC today? We need to plan the technical write-up."
BASE = export(
    service(-1, "2 December 2026"),
    service(5, "Someone joined group by link"),
    msg(10, "Alice Builder", LONGQ + f" Our key is {ADDR} &amp; more"),
    msg(11, "Manish Kumar Barnwal", "Extended to the 9th. See <a href=\"https://example.com/rules\">rules</a> or ask <a href=\"https://t.me/someone_x\">@someone_x</a>.<br>Second line", reply=10, clock="12:05:00"),
    msg(12, None, "thanks a lot, that helps us plan the architecture", reply=11, clock="12:06:00"),
    msg(13, "BMO Alpha -", "Unrelated top-level question about faucet rate limits and miners", clock="13:00:00"),
    msg(14, "Mallory", "", media="Sticker", clock="13:01:00"),
)


def upload(client, html, **data):
    return client.post("/api/telegram/import", files={"file": ("messages.html", html.encode(), "text/html")}, data=data)


# ---------- parser ----------
def test_parser_details():
    p = parse_export(BASE)
    assert p.chat_title == "Test Hackathon"
    assert [m.tg_id for m in p.messages] == [10, 11, 12, 13, 14]  # service messages skipped
    m10, m11, m12, _, m14 = p.messages
    assert "[address-redacted]" in m10.text and ADDR not in m10.text and "& more" in m10.text
    assert m11.reply_to == 10 and m11.links == ["https://example.com/rules"] and m11.mentions == ["@someone_x"]
    assert "\nSecond line" in m11.text
    assert m12.author == "Manish Kumar Barnwal"  # joined message inherits the previous author
    assert m14.attachments[0]["type"] == "Sticker" and m14.text == ""
    assert m11.sent_at.utcoffset() == timedelta(hours=1)
    assert ADDR in parse_export(BASE, redact_addresses=False).messages[0].text


def test_parser_rejects_non_exports():
    import pytest
    from app.core.errors import IngestError
    with pytest.raises(IngestError):
        parse_export("<html><body>hello</body></html>")
    with pytest.raises(IngestError):
        parse_export(export(service(1, "joined")))


def test_name_normalization():
    assert norm_name("BMO Alpha -") == norm_name("bmo  alpha") == "bmo alpha"
    assert norm_name("BMO Alpha 2") != norm_name("BMO Alpha")


# ---------- participants ----------
def test_initial_participants_seeded_with_assumed_consent(client):
    ps = client.get("/api/telegram/participants").json()
    assert {p["display_name"] for p in ps} == {"Manish Kumar Barnwal", "BMO Alpha", "Knot"}
    for p in ps:
        assert p["consent_status"] == "assumed_by_operator" and p["scope"] == "research_analysis"
        assert p["identity_method"] == "display_name" and not p["revoked"] and p["consent_recorded_at"]


def test_participant_crud_and_scope_limits(client):
    r = client.post("/api/telegram/participants", json={"display_name": "Dana", "telegram_user_id": 42, "username": "dana"})
    assert r.status_code == 201 and r.json()["identity_method"] == "telegram_user_id"
    assert client.post("/api/telegram/participants", json={"display_name": "Dana"}).status_code == 409
    assert client.post("/api/telegram/participants", json={"display_name": "Eve", "scope": "model_training"}).status_code == 422
    r = client.patch(f"/api/telegram/participants/{r.json()['id']}", json={"consent_text": "Agreed in chat on 1 Dec"})
    assert r.json()["consent_status"] == "documented"
    assert client.patch("/api/telegram/participants/999", json={}).status_code == 404


# ---------- import ----------
def test_import_builds_threads_with_provenance(client):
    r = upload(client, BASE)
    assert r.status_code == 201, r.text
    j = r.json()
    # participants: 11, 12 (inherits author), 13. Threads: 10-11-12 and 13 are built; the sticker-only 14 is too short.
    assert (j["parsed"], j["new"], j["participant_messages"], j["threads_built"], j["threads_skipped_short"]) == (5, 5, 3, 2, 1)

    srcs = client.get("/api/sources?kind=telegram_thread").json()
    assert len(srcs) == 2
    s = next(x for x in srcs if x["uri"].endswith("/thread/10"))
    assert s["quality_tier"] == "group_discussion" and s["confidence_label"] == "low" and s["source_metadata"]["claims_unverified"]
    assert s["source_metadata"]["participants"] == ["Manish Kumar Barnwal"]
    raw = client.get(f"/api/sources/{s['id']}").json()["raw_text"]
    assert "[address-redacted]" in raw and ADDR not in raw

    msgs = client.get(f"/api/telegram/messages?source_id={s['id']}").json()
    assert [m["tg_message_id"] for m in msgs] == [10, 11, 12]
    assert {m["thread_root_id"] for m in msgs} == {10}
    for m in msgs:  # offsets slice out the message's own line
        assert f"#{m['tg_message_id']} " in raw[m["src_start"]:m["src_end"]]
    # chunk -> messages
    c = client.get(f"/api/sources/{s['id']}/chunks").json()[0]
    prov = client.get(f"/api/telegram/provenance?source_id={s['id']}&start={c['start']}&end={c['end']}").json()
    assert {p["tg_message_id"] for p in prov} == {10, 11, 12}

    only = client.get("/api/telegram/messages?only_participants=true").json()
    assert {m["author_name"] for m in only} == {"Manish Kumar Barnwal", "BMO Alpha -"}
    assert {m["tg_message_id"] for m in only} == {11, 12, 13}
    # non-participants are stored too (operator decision), flagged by absence of participant_id
    assert any(m["participant_id"] is None for m in client.get("/api/telegram/messages").json())


def test_reimport_is_idempotent_and_does_not_extend_retention(client):
    upload(client, BASE)
    before = {m["tg_message_id"]: m["expires_at"] for m in client.get("/api/telegram/messages").json()}
    j = upload(client, BASE).json()
    assert (j["new"], j["existing"], j["threads_built"]) == (0, 5, 0)
    after = {m["tg_message_id"]: m["expires_at"] for m in client.get("/api/telegram/messages").json()}
    assert before == after
    assert len(client.get("/api/sources?kind=telegram_thread").json()) == 2


def test_overlapping_export_updates_thread_in_place(client):
    upload(client, BASE)
    sid = next(x for x in client.get("/api/sources?kind=telegram_thread").json() if x["uri"].endswith("/thread/10"))["id"]
    longer = export(*[BASE.split('<div class="history">')[1].split("</div></div></div></body>")[0]],
                    msg(15, "Knot", "Agreed, the ninth works for us as well, thanks for the update", reply=11, clock="14:00:00"))
    longer = longer.replace('<div class="history">', '<div class="history">')  # no-op, keeps structure explicit
    j = upload(client, longer).json()
    assert j["new"] == 1 and j["threads_built"] == 1
    srcs = client.get("/api/sources?kind=telegram_thread").json()
    assert len(srcs) == 2 and sid in {x["id"] for x in srcs}
    assert "Knot" in client.get(f"/api/sources/{sid}").json()["raw_text"]


def test_edit_updates_text(client):
    upload(client, BASE)
    edited = BASE.replace("Extended to the 9th", "Extended to the 10th")
    j = upload(client, edited).json()
    assert j["edited"] == 1
    sid = next(x for x in client.get("/api/sources?kind=telegram_thread").json() if x["uri"].endswith("/thread/10"))["id"]
    assert "10th" in client.get(f"/api/sources/{sid}").json()["raw_text"]


def test_import_validation(client):
    assert upload(client, "<html>nope</html>").status_code == 422
    assert upload(client, BASE, subnet_id="77").status_code == 404
    r = client.post("/api/telegram/import", files={"file": ("m.html", b"", "text/html")})
    assert r.status_code == 422


# ---------- retention ----------
def _expire(ids_or_all, days=1):
    with get_sessionmaker()() as db:
        q = select(TgMessage)
        for m in db.scalars(q):
            if ids_or_all == "all" or m.tg_message_id in ids_or_all:
                m.expires_at = utcnow() - timedelta(days=days)
        db.commit()


def test_default_retention_is_seven_days(client):
    j = upload(client, BASE).json()
    from datetime import datetime
    exp = datetime.fromisoformat(j["expires_at"].replace("Z", "+00:00"))
    assert timedelta(days=6, hours=23) < exp - utcnow() <= timedelta(days=7)
    assert client.get("/api/telegram/status").json()["retention_days"] == 7


def test_purge_removes_expired_messages_and_derived_sources(client):
    upload(client, BASE)
    assert client.post("/api/telegram/purge").json()["messages_deleted"] == 0
    _expire("all")
    r = client.post("/api/telegram/purge").json()
    assert r["messages_deleted"] == 5
    assert client.get("/api/telegram/messages").json() == []
    assert client.get("/api/sources?kind=telegram_thread").json() == []  # no derived text survives


def test_partial_expiry_rebuilds_thread_without_expired_text(client):
    upload(client, BASE)
    _expire({11})
    client.post("/api/telegram/purge")
    srcs = client.get("/api/sources?kind=telegram_thread").json()
    raws = [client.get(f"/api/sources/{x['id']}").json()["raw_text"] for x in srcs]
    assert raws and all("Extended to the 9th" not in r for r in raws)
    assert any("Alice Builder" in r for r in raws)  # unexpired messages remain


# ---------- revocation ----------
def test_revocation_purges_and_blocks_future_import(client):
    upload(client, BASE)
    mk = next(p for p in client.get("/api/telegram/participants").json() if p["display_name"] == "Manish Kumar Barnwal")
    r = client.post(f"/api/telegram/participants/{mk['id']}/revoke").json()
    assert r["participant"]["revoked"] and r["purged"]["messages_deleted"] >= 1
    assert all(m["author_name"] != "Manish Kumar Barnwal" for m in client.get("/api/telegram/messages").json())
    sources = client.get("/api/sources?kind=telegram_thread").json()
    for s in sources:
        assert "Extended to the 9th" not in client.get(f"/api/sources/{s['id']}").json()["raw_text"]
    j = upload(client, BASE).json()
    assert j["skipped_revoked"] == 2 and all(m["author_name"] != "Manish Kumar Barnwal" for m in client.get("/api/telegram/messages").json())


def test_newly_added_participant_is_flagged_on_next_import(client):
    client.post("/api/telegram/participants", json={"display_name": "Alice Builder"})
    upload(client, BASE)
    m = [m for m in client.get("/api/telegram/messages").json() if m["author_name"] == "Alice Builder"][0]
    assert m["participant_id"] is not None


def test_raw_export_is_not_persisted(client):
    upload(client, BASE)
    with get_sessionmaker()() as db:
        assert all("<html" not in (s.raw_text or "") for s in db.scalars(select(Source)))
