from collections import deque
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import UUID

from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.auth.security import DB, dummy_hash, hasher, identity, issue
from backend.app.models.entities import User, UserProfile
from backend.app.schemas.account import CENTERS, Credentials, Preferences, ProfileView, Update

router = APIRouter(prefix="/api")
Owner = Annotated[UUID, Depends(identity)]
eval_times: deque[float] = deque()
eval_lock = Lock()


def create_profile(db: DB, user: User, prefs: Preferences) -> None:
    db.add(user)
    db.flush()
    lat, lng = CENTERS[prefs.city]
    db.add(UserProfile(user_id=user.id, **prefs.model_dump(), estimated=True,
                       latitude=lat, longitude=lng))


@router.post("/auth/register", status_code=201)
def register(data: Credentials, db: DB) -> dict[str, str]:
    user = User(email=data.email.lower(), password_hash=hasher.hash(data.password.get_secret_value()))
    try:
        create_profile(db, user, Preferences(city="Bengaluru", diet="veg", allergens=[], budget=500))
        return issue(db, user.id)
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "Email already registered") from None
        raise


@router.post("/auth/login")
def login(data: Credentials, db: DB) -> dict[str, str]:
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    try:
        hasher.verify(user.password_hash if user else dummy_hash, data.password.get_secret_value())
    except VerifyMismatchError:
        raise HTTPException(401, "Invalid credentials") from None
    if user is None:
        raise HTTPException(401, "Invalid credentials")
    return issue(db, user.id)


@router.post("/eval/token")
def evaluation(data: Preferences, db: DB) -> dict[str, str]:
    with eval_lock:
        now = monotonic()
        while eval_times and eval_times[0] <= now - 60:
            eval_times.popleft()
        if len(eval_times) >= 600:
            raise HTTPException(429, "Evaluation request limit reached", headers={"Retry-After": "60"})
        eval_times.append(now)
    user = User()
    create_profile(db, user, data)
    return issue(db, user.id)


@router.get("/auth/me")
def me(owner: Owner, db: DB) -> dict[str, str | None]:
    return {"id": str(owner), "email": db.get(User, owner).email}


@router.get("/profile", response_model=ProfileView)
def profile(owner: Owner, db: DB) -> UserProfile:
    return db.get(UserProfile, owner)


@router.patch("/profile", response_model=ProfileView)
def update(data: Update, owner: Owner, db: DB) -> UserProfile:
    row = db.get(UserProfile, owner, with_for_update=True)
    if data.city and data.city != row.city:
        row.latitude, row.longitude = CENTERS[data.city]
        row.estimated = True
        row.address = None
    if data.latitude is not None:
        row.estimated = False
    elif "address" in data.model_fields_set and row.address != data.address:
        row.latitude, row.longitude = CENTERS[data.city or row.city]
        row.estimated = True
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    db.commit()
    return row
