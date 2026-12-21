"""Public wire models. Internal records and credentials never enter output schemas."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.catalogue import Filters
from backend.app.schemas.checkout import Place, Quantity, Selection


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


DishId = Annotated[str, Field(min_length=1, max_length=5)]


class MenuInput(Filters):
    restaurant_id: str = Field(min_length=1, max_length=4)


class ChangeQuantity(Quantity):
    dish_id: DishId


class DishInput(Empty):
    dish_id: DishId


class Replace(Selection):
    old_dish_id: DishId


class Confirm(Place):
    confirmation_id: str = Field(min_length=1, max_length=128)


class OrderInput(Empty):
    order_id: UUID


class Item(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int


class CartView(BaseModel):
    version: int
    restaurant_id: str | None
    restaurant: str | None
    items: list[Item]
    total: int
    budget: int
    max_budget: int | None
    diets: list[str]
    excluded_allergens: list[str]
    eta_minutes: int
    eta_estimated: bool
    additional_required: bool


class Preview(CartView):
    delivery_city: str
    address_source: str
    confirmation_id: str
    expires_at: datetime


class Placed(BaseModel):
    order_id: UUID
    total: int
    status: str


class Acknowledgement(BaseModel):
    code: Literal["ADDITIONAL_CONFIRMATION_REQUIRED"]
    acknowledgement: str
    expires_at: datetime


class OrderSummary(Placed):
    created_at: datetime


class RecentOrders(BaseModel):
    orders: list[OrderSummary]


class Transition(BaseModel):
    status: str
    at: datetime


class Tracked(Placed):
    restaurant_id: str
    items: list[Item]
    history: list[Transition]
