from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import not_found
from app.models import Child
from app.services import audit_service


def get_owned_child(db: Session, parent_id: int, child_id: int) -> Child:
    child = db.scalar(select(Child).where(Child.id == child_id, Child.parent_id == parent_id))
    if child is None:
        raise not_found("Child")
    return child


def add_child(db: Session, parent_id: int, name: str, birth_year: int, ip: str | None) -> Child:
    """Creates the child and its audit row (flushed, not committed): the caller commits."""
    child = Child(parent_id=parent_id, name=name, birth_year=birth_year)
    db.add(child)
    db.flush()
    audit_service.record(
        db,
        actor_type="parent",
        actor_id=parent_id,
        action="child.create",
        target_type="child",
        target_id=child.id,
        child_id=child.id,
        old=None,
        new={"name": name, "birth_year": birth_year},
        ip=ip,
    )
    return child


def create_child(db: Session, parent_id: int, name: str, birth_year: int, ip: str | None) -> Child:
    child = add_child(db, parent_id, name, birth_year, ip)
    db.commit()
    return child


def list_children(db: Session, parent_id: int) -> list[Child]:
    return list(db.scalars(select(Child).where(Child.parent_id == parent_id).order_by(Child.id)))
