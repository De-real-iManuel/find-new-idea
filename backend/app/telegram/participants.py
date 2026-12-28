from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Participant
from app.telegram.export_parser import norm_name

INITIAL_PARTICIPANTS = ["Manish Kumar Barnwal", "BMO Alpha", "Knot"]
ASSUMED_TEXT = "Consent assumed by the operator. No consent text is on file; replace with documented text when available."


def seed_participants(db: Session) -> int:
    created = 0
    for name in INITIAL_PARTICIPANTS:
        if db.scalar(select(Participant).where(Participant.display_name == name)) is None:
            db.add(Participant(display_name=name, aliases=[], consent_text=ASSUMED_TEXT))
            created += 1
    db.commit()
    return created


def name_index(db: Session) -> tuple[dict[str, Participant], set[str]]:
    """Map normalized names to active participants; also return the set of revoked normalized names."""
    active: dict[str, Participant] = {}
    revoked: set[str] = set()
    for p in db.scalars(select(Participant)):
        for n in [p.display_name, *(p.aliases or [])]:
            key = norm_name(n)
            if p.revoked_at is not None:
                revoked.add(key)
            else:
                active[key] = p
    return active, revoked
