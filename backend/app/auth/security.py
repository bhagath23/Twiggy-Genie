from datetime import UTC, datetime, timedelta
import hashlib
import secrets
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.db.session import db_session
from backend.app.models.entities import AccessToken

DB = Annotated[Session, Depends(db_session)]
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(32))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def issue(db: Session, user_id: UUID) -> dict[str, str]:
    raw = secrets.token_urlsafe(32)
    db.add(AccessToken(user_id=user_id, digest=digest(raw),
                       expires_at=datetime.now(UTC) + timedelta(hours=24)))
    db.commit()
    return {"token": raw}


def token_owner(db: Session, token: str) -> UUID | None:
    if len(token) != 43:
        return None
    return db.scalar(select(AccessToken.user_id).where(
        AccessToken.digest == digest(token), AccessToken.expires_at > func.now()))


def identity(db: DB, credential: Annotated[HTTPAuthorizationCredentials | None,
             Depends(HTTPBearer(auto_error=False))]) -> UUID:
    owner = token_owner(db, credential.credentials) if credential else None
    if owner is not None:
        return owner
    raise HTTPException(401, "Invalid or expired bearer token", headers={"WWW-Authenticate": "Bearer"})
