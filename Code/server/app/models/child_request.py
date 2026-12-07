from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow_default
from app.security.fieldcrypt import EncryptedText


class ChildRequest(Base):
    __tablename__ = "child_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    child_id: Mapped[int] = mapped_column(ForeignKey("children.id", ondelete="CASCADE"))
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(EncryptedText("child_requests.message"))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(default=utcnow_default)
    resolved_at: Mapped[datetime | None]
    resolved_by_parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("parents.id", ondelete="SET NULL")
    )
    response_message: Mapped[str | None] = mapped_column(EncryptedText("child_requests.response_message"))
