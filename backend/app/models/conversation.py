from uuid import UUID, uuid4
from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.models.entities import Base


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    memory: Mapped[dict] = mapped_column(JSONB, default=dict)
    phase: Mapped[str] = mapped_column(default="normal")
    pending: Mapped[bytes | None]


class Turn(Base):
    __tablename__ = "conversation_turns"
    __table_args__ = (UniqueConstraint("owner", "request_id"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    conversation: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    request_id: Mapped[UUID]
    user_text: Mapped[str]
    answer: Mapped[str] = mapped_column(default="")
    events: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(default="running")
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
