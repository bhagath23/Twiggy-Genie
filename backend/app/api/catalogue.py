from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.auth.security import DB, identity
from backend.app.schemas.catalogue import Filters, Menu, RestaurantInfo, Results
from backend.app.services import catalogue

router = APIRouter(prefix="/api/restaurants", tags=["catalogue"])
Owner = Annotated[UUID, Depends(identity)]
Options = Annotated[Filters, Query()]


@router.get("")
def search(owner: Owner, db: DB, filters: Options) -> Results:
    return catalogue.search(db, owner, filters)


@router.get("/{restaurant_id}")
def detail(restaurant_id: str, owner: Owner, db: DB) -> RestaurantInfo:
    return catalogue.restaurant(db, restaurant_id)


@router.get("/{restaurant_id}/menu")
def menu(restaurant_id: str, owner: Owner, db: DB, filters: Options) -> Menu:
    return catalogue.menu(db, owner, restaurant_id, filters)
