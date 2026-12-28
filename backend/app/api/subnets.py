from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import SubnetCreate, SubnetOut, SubnetUpdate
from app.core.errors import ConflictError, NotFoundError
from app.db.models import Subnet
from app.db.session import get_db

router = APIRouter(prefix="/subnets", tags=["subnets"])


def _get(db: Session, subnet_id: int) -> Subnet:
    s = db.get(Subnet, subnet_id)
    if s is None:
        raise NotFoundError(f"Subnet {subnet_id} not found")
    return s


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise ConflictError("A subnet with this netuid already exists") from e


@router.post("", response_model=SubnetOut, status_code=201)
def create_subnet(body: SubnetCreate, db: Session = Depends(get_db)):
    s = Subnet(**body.model_dump())
    db.add(s)
    _commit(db)
    return s


@router.get("", response_model=list[SubnetOut])
def list_subnets(db: Session = Depends(get_db)):
    return db.scalars(select(Subnet).order_by(Subnet.id)).all()


@router.get("/{subnet_id}", response_model=SubnetOut)
def get_subnet(subnet_id: int, db: Session = Depends(get_db)):
    return _get(db, subnet_id)


@router.patch("/{subnet_id}", response_model=SubnetOut)
def update_subnet(subnet_id: int, body: SubnetUpdate, db: Session = Depends(get_db)):
    s = _get(db, subnet_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if k == "name" and v is None:
            continue
        setattr(s, k, v)
    _commit(db)
    return s


@router.delete("/{subnet_id}", status_code=204)
def delete_subnet(subnet_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, subnet_id))  # sources keep existing: FK is SET NULL
    db.commit()
    return Response(status_code=204)
