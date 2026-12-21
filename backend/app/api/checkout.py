from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from backend.app.auth.security import DB, identity
from backend.app.schemas.checkout import Place, Quantity, Selection
from backend.app.services.cart import Basket
from backend.app.services import orders

router = APIRouter(prefix="/api", tags=["checkout"])
Owner = Annotated[UUID, Depends(identity)]


@router.get("/cart")
def view(db: DB, owner: Owner) -> dict:
    return Basket(db, owner).summary()


@router.post("/cart/items")
def add(data: Selection, db: DB, owner: Owner) -> dict:
    return Basket(db, owner).add(data)


@router.put("/cart/items/{dish_id}")
def replace(dish_id: str, data: Selection, db: DB, owner: Owner) -> dict:
    return Basket(db, owner).add(data, replace=dish_id)


@router.patch("/cart/items/{dish_id}")
def update(dish_id: str, data: Quantity, db: DB, owner: Owner) -> dict:
    return Basket(db, owner).update(dish_id, data.quantity)


@router.delete("/cart/items/{dish_id}")
def remove(dish_id: str, db: DB, owner: Owner) -> dict:
    cart = Basket(db, owner)
    cart.remove(dish_id)
    return cart.finish(validate=False)


@router.delete("/cart")
def clear(db: DB, owner: Owner) -> dict:
    cart = Basket(db, owner)
    changed = bool(cart.items)
    cart.reset()
    return cart.finish(validate=False, changed=changed)


@router.post("/orders/preview")
def preview(db: DB, owner: Owner) -> dict:
    return orders.preview(db, owner)


@router.post("/orders")
def place(db: DB, owner: Owner, data: Place | None = None) -> dict:
    return orders.place(db, owner, data or Place())


@router.get("/orders")
def listing(db: DB, owner: Owner) -> list[dict]:
    return orders.orders(db, owner)


@router.get("/orders/{order_id}")
def track(order_id: UUID, db: DB, owner: Owner) -> dict:
    return orders.track(db, owner, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: UUID, db: DB, owner: Owner) -> dict:
    return orders.track(db, owner, order_id, cancel=True)
