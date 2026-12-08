from datetime import datetime

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow_default
from app.security.fieldcrypt import EncryptedInt, EncryptedText


class Child(Base):
    __tablename__ = "children"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int] = mapped_column(ForeignKey("parents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(EncryptedText("children.name"))
    birth_year: Mapped[int] = mapped_column(EncryptedInt("children.birth_year"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow_default)

    parent: Mapped["Parent"] = relationship(back_populates="children")
    devices: Mapped[list["Device"]] = relationship(
        back_populates="child", cascade="all, delete-orphan", passive_deletes=True
    )
