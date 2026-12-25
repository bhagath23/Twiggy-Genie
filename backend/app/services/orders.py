from datetime import UTC, datetime, timedelta
import json
from math import ceil, isfinite
import os
import secrets
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.security import digest
from backend.app.models.checkout import Confirmation, Order, OrderItem, StatusEvent
from backend.app.models.entities import Dish, Restaurant
from backend.app.schemas.account import ProfileView
from backend.app.schemas.checkout import Place
from backend.app.services.cart import Basket, Code, CommerceError
from backend.app.services.delivery import haversine_km

STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


def now() -> datetime:
    return datetime.now(UTC)


def seconds(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if not 1 <= value <= 86400:
        raise ValueError(f"{name} must be in 1..86400 seconds")
    return value


def delivery_eta_minutes(prep_minutes: float, distance_km: float) -> float:
    """Compute delivery ETA in minutes as prep_time + (distance * 1.2)."""
    return max(0.0, prep_minutes) + max(0.0, distance_km) * 1.2


def eta_step_seconds(prep_minutes: float, distance_km: float) -> int:
    """Derive per-stage transition interval from ETA = prep_time + (distance * 1.2).

    ORDER_TIME_SCALE optionally compresses wall-clock time for demos (default 1.0).
    Explicit ORDER_STEP_SECONDS overrides the computed interval for deterministic tests.
    """
    if os.getenv("ORDER_STEP_SECONDS") is not None:
        return seconds("ORDER_STEP_SECONDS", 60)
    eta_minutes = delivery_eta_minutes(prep_minutes, distance_km)
    time_scale = float(os.getenv("ORDER_TIME_SCALE", "1"))
    if not isfinite(time_scale) or time_scale <= 0:
        raise ValueError("ORDER_TIME_SCALE must be a positive finite number")
    transitions = len(STATES) - 1
    return max(1, min(86400, ceil((eta_minutes * 60.0) / (transitions * time_scale))))


def fingerprint(cart: Basket, summary: dict) -> str:
    profile = ProfileView.model_validate(cart.profile).model_dump()
    return digest(json.dumps([summary, profile], sort_keys=True, separators=(",", ":")))


def preview(db: Session, owner: UUID) -> dict:
    cart = Basket(db, owner)
    if not cart.items:
        raise CommerceError(Code.EMPTY_CART)
    summary = cart.summary(validate=True)
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(seconds=seconds("CONFIRMATION_TTL_SECONDS", 300))
    db.add(Confirmation(digest=digest(token), user_id=owner, cart_version=cart.cart.version,
                        expires_at=expires, snapshot_digest=fingerprint(cart, summary)))
    db.commit()
    return dict(summary, confirmation_id=token, expires_at=expires)


def place(db: Session, owner: UUID, data: Place) -> dict:
    if not data.confirmation_id:
        raise CommerceError(Code.CONFIRMATION_REQUIRED)
    cart = Basket(db, owner)
    confirm = db.scalar(select(Confirmation).where(Confirmation.digest == digest(data.confirmation_id),
                        Confirmation.user_id == owner).with_for_update())
    if confirm is None:
        raise CommerceError(Code.CONFIRMATION_REQUIRED)
    if confirm.consumed:
        raise CommerceError(Code.CONFIRMATION_ALREADY_USED)
    if confirm.expires_at <= now():
        raise CommerceError(Code.CONFIRMATION_EXPIRED)
    summary = cart.summary()
    if cart.cart.version != confirm.cart_version or fingerprint(cart, summary) != confirm.snapshot_digest:
        raise CommerceError(Code.CONFIRMATION_STALE)
    cart.summary(validate=True)
    stamp = now()
    if confirm.expires_at <= stamp:
        raise CommerceError(Code.CONFIRMATION_EXPIRED)
    if summary["additional_required"]:
        valid = (data.acknowledgement and confirm.challenge_digest and confirm.challenge_expires > stamp
                 and secrets.compare_digest(digest(data.acknowledgement), confirm.challenge_digest))
        if not valid:
            if data.acknowledgement:
                raise CommerceError(Code.ADDITIONAL_CONFIRMATION_REQUIRED)
            challenge = secrets.token_urlsafe(32)
            expires = min(confirm.expires_at, stamp + timedelta(seconds=60))
            confirm.challenge_digest = digest(challenge)
            confirm.challenge_expires = expires
            db.commit()
            return dict(code=Code.ADDITIONAL_CONFIRMATION_REQUIRED, acknowledgement=challenge, expires_at=expires)

    restaurant = db.get(Restaurant, cart.cart.restaurant_id)
    dish_rows = db.scalars(select(Dish).where(Dish.id.in_(cart.items))).all()
    prep_minutes = max((d.prep_minutes for d in dish_rows), default=0)
    distance_km = haversine_km(cart.profile.latitude, cart.profile.longitude, restaurant.lat, restaurant.lng)
    order = Order(user_id=owner, restaurant_id=cart.cart.restaurant_id, confirmation_digest=confirm.digest,
                  status="PLACED", total=summary["total"], created_at=stamp,
                  step_seconds=eta_step_seconds(prep_minutes, distance_km))
    db.add(order)
    db.flush()
    db.add_all(OrderItem(order_id=order.id, **row) for row in summary["items"])
    db.add(StatusEvent(order_id=order.id, status="PLACED", created_at=stamp))
    confirm.consumed = True
    cart.reset()
    cart.persist()
    result = dict(order_id=order.id, status=order.status, total=order.total)
    db.commit()
    return result


def advance(db: Session, order: Order, stamp: datetime) -> None:
    if order.status in ("CANCELLED", "DELIVERED"):
        return
    for index in range(STATES.index(order.status) + 1, len(STATES)):
        due = order.created_at + timedelta(seconds=index * order.step_seconds)
        if due > stamp:
            break
        order.status = STATES[index]
        db.add(StatusEvent(order_id=order.id, status=order.status, created_at=due))


def orders(db: Session, owner: UUID) -> list[dict]:
    rows = db.scalars(select(Order).where(Order.user_id == owner)
                      .order_by(Order.created_at.desc(), Order.id).with_for_update()).all()
    stamp = now()
    for row in rows:
        advance(db, row, stamp)
    result = [dict(order_id=r.id, total=r.total, status=r.status, created_at=r.created_at) for r in rows]
    db.commit()
    return result


def track(db: Session, owner: UUID, order_id: UUID, cancel: bool = False) -> dict:
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == owner).with_for_update())
    if order is None:
        raise CommerceError(Code.ORDER_NOT_FOUND, 404)
    stamp = now()
    advance(db, order, stamp)
    if cancel:
        if order.status not in ("PLACED", "ACCEPTED"):
            db.commit()  # Persist elapsed transitions even on a rejected cancellation.
            raise CommerceError(Code.CANCELLATION_NOT_ALLOWED)
        order.status = "CANCELLED"
        db.add(StatusEvent(order_id=order.id, status=order.status, created_at=stamp))
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.dish_id))
    history = db.scalars(select(StatusEvent).where(StatusEvent.order_id == order_id)
                         .order_by(StatusEvent.created_at, StatusEvent.status == "CANCELLED", StatusEvent.status))
    result = dict(order_id=order.id, restaurant_id=order.restaurant_id, status=order.status, total=order.total,
                  items=[dict(dish_id=i.dish_id, name=i.name, unit_price=i.unit_price, quantity=i.quantity) for i in items],
                  history=[dict(status=e.status, at=e.created_at) for e in history])
    db.commit()
    return result

