"""Authenticated endpoint for time-of-day and weather-aware food suggestions."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.auth.security import DB, identity
from backend.app.models.entities import UserProfile
from backend.app.schemas.suggestions import SuggestionsResponse
from backend.app.services.suggestions import get_suggestions

router = APIRouter(prefix="/api/suggestions", tags=["suggestions"])
Owner = Annotated[UUID, Depends(identity)]


@router.get("")
def suggestions(
    owner: Owner,
    db: DB,
    max_budget: int | None = Query(default=None, ge=1, le=2147483647),
) -> SuggestionsResponse:
    profile = db.get(UserProfile, owner)
    return get_suggestions(db, owner, profile.city, max_budget=max_budget)
