from datetime import datetime

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow_default


class Policy(Base):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("child_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    child_id: Mapped[int] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"))
    version: Mapped[int]
    rules_json: Mapped[str] = mapped_column(Text)
    signature: Mapped[str] = mapped_column(String)
    created_by_parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("parents.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow_default)
    is_active: Mapped[bool] = mapped_column(default=True)
