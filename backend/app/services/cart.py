"""A request-scoped cart, serialized by the owner's profile row lock."""
from enum import StrEnum
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.guardrails.catalogue import allergens_allow, diet_allows
from backend.app.models.checkout import Cart, CartItem
from backend.app.models.entities import Dish, Restaurant, UserProfile
from backend.app.schemas.checkout import Selection
from backend.app.services.delivery import Delivery, haversine_km


class Code(StrEnum):
    ALLERGEN_VIOLATION = "ALLERGEN_VIOLATION"
    DIET_VIOLATION = "DIET_VIOLATION"
    RESTAURANT_CLOSED = "RESTAURANT_CLOSED"
    RESTAURANT_MISMATCH = "RESTAURANT_MISMATCH"
    CITY_MISMATCH = "CITY_MISMATCH"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    DISH_NOT_FOUND = "DISH_NOT_FOUND"
    ITEM_NOT_FOUND = "ITEM_NOT_FOUND"
    INVALID_QUANTITY = "INVALID_QUANTITY"
    EMPTY_CART = "EMPTY_CART"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    CONFIRMATION_STALE = "CONFIRMATION_STALE"
    CONFIRMATION_ALREADY_USED = "CONFIRMATION_ALREADY_USED"
    ADDITIONAL_CONFIRMATION_REQUIRED = "ADDITIONAL_CONFIRMATION_REQUIRED"
    ORDER_NOT_FOUND = "ORDER_NOT_FOUND"
    CANCELLATION_NOT_ALLOWED = "CANCELLATION_NOT_ALLOWED"


class CommerceError(Exception):
    def __init__(self, code: Code, status: int = 409):
        self.code = code
        self.status = status


class Basket:
    def __init__(self, db: Session, owner: UUID):
        self.db = db
        self.profile = db.get(UserProfile, owner, with_for_update=True)
        self.cart = db.get(Cart, owner)
        if self.cart is None:
            self.cart = Cart(user_id=owner)
            db.add(self.cart)
            db.flush()
        self.items = dict(db.execute(select(CartItem.dish_id, CartItem.quantity)
                                     .where(CartItem.user_id == owner)).all())

    def reset(self) -> None:
        self.items.clear()
        self.cart.restaurant_id = None
        self.cart.max_budget = None
        self.cart.diets = []
        self.cart.excluded = []

    def remove(self, dish_id: str) -> None:
        if dish_id not in self.items:
            raise CommerceError(Code.ITEM_NOT_FOUND, 404)
        del self.items[dish_id]

    def select_dish(self, data: Selection) -> None:
        dish = self.db.get(Dish, data.dish_id)
        if dish is None:
            raise CommerceError(Code.DISH_NOT_FOUND, 404)
        c = self.cart
        if c.restaurant_id and c.restaurant_id != dish.restaurant_id:
            raise CommerceError(Code.RESTAURANT_MISMATCH)
        c.restaurant_id = dish.restaurant_id
        if data.diet:
            c.diets = sorted(set(c.diets) | {data.diet})
        c.excluded = sorted(set(c.excluded).union(data.excluded_allergens))
        if data.max_budget is not None:
            if c.max_budget is not None and data.max_budget > c.max_budget:
                raise CommerceError(Code.BUDGET_EXCEEDED)
            c.max_budget = data.max_budget
        self.items[dish.id] = self.items.get(dish.id, 0) + data.quantity

    def summary(self, validate: bool = False) -> dict:
        c, p = self.cart, self.profile
        budget = c.max_budget if c.max_budget is not None else p.budget
        rows = []
        eta = 0
        name = None
        if self.items:
            restaurant = self.db.get(Restaurant, c.restaurant_id, with_for_update={"read": True})
            name = restaurant.name
            if validate and restaurant.city != p.city:
                raise CommerceError(Code.CITY_MISMATCH)
            if validate and not restaurant.is_open:
                raise CommerceError(Code.RESTAURANT_CLOSED)
            distance = haversine_km(p.latitude, p.longitude, restaurant.lat, restaurant.lng)
            travel = Delivery.configured().travel_minutes(distance)
            dishes = self.db.scalars(select(Dish).where(Dish.id.in_(self.items)).order_by(Dish.id)
                                     .with_for_update(read=True).execution_options(populate_existing=True))
            for d in dishes:
                qty = self.items[d.id]
                if validate:
                    if d.restaurant_id != c.restaurant_id:
                        raise CommerceError(Code.RESTAURANT_MISMATCH)
                    if not 1 <= qty <= 99:
                        raise CommerceError(Code.INVALID_QUANTITY)
                    if not all(diet_allows(diet, d.veg_type, d.jain_friendly) for diet in [p.diet, *c.diets]):
                        raise CommerceError(Code.DIET_VIOLATION)
                    if not allergens_allow(set(p.allergens + c.excluded), d.allergens):
                        raise CommerceError(Code.ALLERGEN_VIOLATION)
                eta = max(eta, d.prep_minutes + travel)
                rows.append(dict(dish_id=d.id, name=d.name, unit_price=d.price, quantity=qty))
        total = sum(row["quantity"] * row["unit_price"] for row in rows)
        if validate and total > budget:
            raise CommerceError(Code.BUDGET_EXCEEDED)
        return dict(version=c.version, items=rows, restaurant_id=c.restaurant_id, restaurant=name,
                    total=total, budget=budget, max_budget=c.max_budget, diets=c.diets,
                    excluded_allergens=c.excluded, eta_minutes=eta, eta_estimated=p.estimated,
                    delivery_city=p.city, delivery_address=p.address,
                    address_source="city_reference" if p.estimated and not p.address else "profile",
                    additional_required=total > 2000 or budget > p.budget)

    def persist(self) -> None:
        if not self.items:
            self.reset()
        self.cart.version += 1
        owner = self.cart.user_id
        self.db.execute(delete(CartItem).where(CartItem.user_id == owner))
        self.db.add_all(CartItem(user_id=owner, dish_id=d, quantity=q) for d, q in self.items.items())

    def finish(self, validate: bool = True, changed: bool = True) -> dict:
        if not self.items:
            self.reset()
        result = self.summary(validate=validate)
        if changed:
            self.persist()
            result["version"] = self.cart.version
        self.db.commit()
        return result

    def add(self, data: Selection, replace: str | None = None) -> dict:
        before = (self.items.copy(), self.cart.diets, self.cart.excluded, self.cart.max_budget)
        if replace is not None:
            self.remove(replace)
        self.select_dish(data)
        return self.finish(changed=before != (self.items, self.cart.diets, self.cart.excluded, self.cart.max_budget))

    def update(self, dish_id: str, quantity: int) -> dict:
        if dish_id not in self.items:
            raise CommerceError(Code.ITEM_NOT_FOUND, 404)
        changed = self.items[dish_id] != quantity
        self.items[dish_id] = quantity
        return self.finish(changed=changed)

