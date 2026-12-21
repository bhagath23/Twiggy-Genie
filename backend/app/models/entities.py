from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = (CheckConstraint("budget > 0"), CheckConstraint("diet IN ('veg','jain','eggetarian','nonveg')"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    city: Mapped[str]
    diet: Mapped[str]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String))
    budget: Mapped[int]
    address: Mapped[str | None]
    latitude: Mapped[float]
    longitude: Mapped[float]
    estimated: Mapped[bool]


class AccessToken(Base):
    __tablename__ = "access_tokens"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(4), primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (CheckConstraint("price > 0 AND prep_minutes > 0 AND spice_level BETWEEN 0 AND 5"),
                      CheckConstraint("veg_type IN ('veg','egg','nonveg')"))
    id: Mapped[str] = mapped_column(String(5), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String))
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]
