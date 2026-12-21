from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.models.entities import Base


class Cart(Base):
    __tablename__ = "carts"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(default=0)
    diets: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    excluded: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    max_budget: Mapped[int | None]


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (CheckConstraint("quantity between 1 and 99"),)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("carts.user_id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class Confirmation(Base):
    __tablename__ = "order_confirmations"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("carts.user_id"), index=True)
    cart_version: Mapped[int]
    snapshot_digest: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed: Mapped[bool] = mapped_column(default=False)
    challenge_digest: Mapped[str | None]
    challenge_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    confirmation_digest: Mapped[str] = mapped_column(ForeignKey("order_confirmations.digest"), unique=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    total: Mapped[int]
    status: Mapped[str]
    step_seconds: Mapped[int]


class OrderItem(Base):
    __tablename__ = "order_items"
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    unit_price: Mapped[int]
    quantity: Mapped[int]


class StatusEvent(Base):
    __tablename__ = "order_status_history"
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    status: Mapped[str] = mapped_column(primary_key=True)
