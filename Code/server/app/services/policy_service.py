import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk_shared.policy_defaults import default_rules_for_age
from ogk_shared.policy_schema import PolicyRules, canonical_json
from app import clock
from app.errors import DomainError
from app.models import Policy
from app.security.signing import sign_policy
from app.services import audit_service
from app.services.child_service import get_owned_child


def get_current_policy(db: Session, child_id: int) -> Policy | None:
    return db.scalar(select(Policy).where(Policy.child_id == child_id).order_by(Policy.version.desc()).limit(1))


def ensure_default_policy(db: Session, priv: Ed25519PrivateKey, parent_id: int, child_id: int, ip: str | None) -> None:
    """First policy of a child, by age. Does nothing when the child already has one."""
    if get_current_policy(db, child_id) is not None:
        return
    child = get_owned_child(db, parent_id, child_id)
    age = clock.utcnow().year - child.birth_year
    create_policy(db, priv, parent_id, child_id, default_rules_for_age(age), ip)


def list_history(db: Session, child_id: int) -> list[Policy]:
    return list(db.scalars(select(Policy).where(Policy.child_id == child_id).order_by(Policy.version.desc())))


def create_policy(
    db: Session, priv: Ed25519PrivateKey, parent_id: int, child_id: int, rules: PolicyRules, ip: str | None
) -> Policy:
    get_owned_child(db, parent_id, child_id)
    previous = get_current_policy(db, child_id)
    version = (db.scalar(select(func.max(Policy.version)).where(Policy.child_id == child_id)) or 0) + 1
    canonical = canonical_json(rules)
    for old in db.scalars(select(Policy).where(Policy.child_id == child_id, Policy.is_active)):
        old.is_active = False
    policy = Policy(
        child_id=child_id,
        version=version,
        rules_json=canonical,
        signature=sign_policy(priv, version, canonical),
        created_by_parent_id=parent_id,
        is_active=True,
    )
    db.add(policy)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise DomainError(409, "POLICY_CONFLICT", "Policy was updated concurrently; retry") from None
    audit_service.record(
        db,
        actor_type="parent",
        actor_id=parent_id,
        action="policy.update",
        target_type="policy",
        target_id=policy.id,
        child_id=child_id,
        old=json.loads(previous.rules_json) if previous else None,
        new=json.loads(canonical),
        ip=ip,
    )
    db.commit()
    return policy
