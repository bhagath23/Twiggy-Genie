from uuid import UUID

from sqlalchemy import Select, false, or_, select
from sqlalchemy.orm import Session

from backend.app.guardrails.catalogue import allergens_allow, diet_allows
from backend.app.models.entities import Dish, Restaurant, UserProfile
from backend.app.schemas.catalogue import (DishInfo, Filters, Match, MatchBlockers, Menu,
                                           RestaurantInfo, Results, SearchInput, SearchResults)
from backend.app.services.delivery import Delivery, haversine_km
from backend.app.services.catalogue_terms import dessert_category, dish_terms, unique_correction


class UnknownRestaurant(LookupError):
    pass


def restaurant(db: Session, restaurant_id: str) -> RestaurantInfo:
    row = db.get(Restaurant, restaurant_id)
    if row is None:
        raise UnknownRestaurant
    return RestaurantInfo.model_validate(row)


def _menu(info: RestaurantInfo, profile: UserProfile, budget: int) -> Menu:
    return Menu(**info.model_dump(), dishes=[], eta_estimated=profile.estimated,
                budget_increase_requires_approval=budget > profile.budget)


def _candidates(profile: UserProfile, f: Filters, restaurant_id: str | None) -> Select:
    query = select(Restaurant, Dish).join(Dish).where(
        Restaurant.city == (f.city or profile.city),
    )
    if restaurant_id is not None:
        query = query.where(Restaurant.id == restaurant_id)
    cuisine = "Desserts" if dessert_category(f.cuisine) else f.cuisine
    for column, term in ((Restaurant.name, f.restaurant_name), (Restaurant.cuisine, cuisine)):
        if term:
            query = query.where(column.icontains(term, autoescape=True))
    if dessert_category(f.dish_name):
        query = query.where(Restaurant.cuisine.ilike("Desserts"))
    elif f.dish_name:
        groups = dish_terms(f.dish_name)
        if not groups:
            query = query.where(false())
        for terms in groups:
            query = query.where(or_(*(Dish.name.icontains(term, autoescape=True) for term in terms)))
    return query


def _matches(db: Session, profile: UserProfile, f: Filters, budget: int,
             restaurant_id: str | None = None) -> list[Menu]:
    # Integer division also avoids PostgreSQL int4 overflow for large quantities.
    query = _candidates(profile, f, restaurant_id).where(
        Restaurant.is_open, Restaurant.rating >= f.min_restaurant_rating, Dish.rating >= f.min_dish_rating,
        Dish.spice_level.between(f.min_spice, f.max_spice),
        Dish.price.between(f.min_price, min(budget // f.quantity, f.max_price if f.max_price is not None else budget)),
    )
    excluded = set(profile.allergens).union(f.excluded_allergens)
    delivery = Delivery.configured()
    travel: dict[str, int] = {}
    menus: dict[str, Menu] = {}
    for r, d in db.execute(query):
        if not all(diet_allows(diet, d.veg_type, d.jain_friendly) for diet in (profile.diet, f.diet or profile.diet)):
            continue
        if not allergens_allow(excluded, d.allergens):
            continue
        if r.id not in travel:
            distance = haversine_km(profile.latitude, profile.longitude, r.lat, r.lng)
            travel[r.id] = delivery.travel_minutes(distance)
        eta = travel[r.id] + d.prep_minutes
        if f.max_eta is not None and eta > f.max_eta:
            continue
        if r.id not in menus:
            menus[r.id] = _menu(RestaurantInfo.model_validate(r), profile, budget)
        menus[r.id].dishes.append(Match(**DishInfo.model_validate(d).model_dump(),
                                        total_price=d.price * f.quantity, eta_minutes=eta))

    def dish_key(d: Match) -> tuple[float, str]:
        return ({"price": d.price, "eta": d.eta_minutes, "rating": -d.rating, "id": 0}[f.sort], d.id)

    def restaurant_key(r: Menu) -> tuple[float, str]:
        best = -r.rating if f.sort == "rating" else dish_key(r.dishes[0])[0]
        return best, r.id

    for menu in menus.values():
        menu.dishes.sort(key=dish_key)
    return sorted(menus.values(), key=restaurant_key)


def search(db: Session, owner: UUID, filters: Filters) -> Results:
    profile = db.get(UserProfile, owner)
    budget = profile.budget if filters.max_budget is None else filters.max_budget
    rows = _matches(db, profile, filters, budget)
    return Results(restaurants=rows[filters.offset:filters.offset + filters.limit], total=len(rows))


def _blockers(db: Session, profile: UserProfile, filters: SearchInput) -> MatchBlockers | None:
    if not filters.dish_name:
        return None
    excluded = set(profile.allergens).union(filters.excluded_allergens)
    diets = {profile.diet, filters.diet or profile.diet}
    blockers = MatchBlockers()
    for restaurant, dish in db.execute(_candidates(profile, filters, filters.restaurant_id)):
        if not restaurant.is_open:
            blockers.closed = True
            continue
        conflicts = excluded.intersection(dish.allergens)
        mismatches = {d for d in diets if not diet_allows(d, dish.veg_type, dish.jain_friendly)}
        if not conflicts and not mismatches:
            # At least one open match passed the safety checks. Don't attribute
            # the empty result to allergies or diet when another limit decided it.
            return None
        blockers.allergens = sorted(set(blockers.allergens) | conflicts)
        blockers.diets = sorted(set(blockers.diets) | mismatches)
    return blockers if blockers.allergens or blockers.diets or blockers.closed else None


def tool_search(db: Session, owner: UUID, filters: SearchInput) -> SearchResults:
    profile = db.get(UserProfile, owner)
    budget = profile.budget if filters.max_budget is None else filters.max_budget
    rows = _matches(db, profile, filters, budget, filters.restaurant_id)
    if not rows and filters.explain_no_match and filters.dish_name and not dessert_category(filters.dish_name):
        literal = _candidates(profile, filters, filters.restaurant_id).with_only_columns(Dish.id).limit(1)
        if db.scalar(literal) is None:
            scoped = filters.model_copy(update={"dish_name":None})
            names = list(db.scalars(_candidates(profile, scoped, filters.restaurant_id).with_only_columns(Dish.name)))
            corrected = unique_correction(filters.dish_name, names)
            if corrected:
                filters = filters.model_copy(update={"dish_name":corrected})
                rows = _matches(db, profile, filters, budget, filters.restaurant_id)
    blocked = _blockers(db, profile, filters) if filters.explain_no_match and not rows else None
    return SearchResults(restaurants=rows[filters.offset:filters.offset + filters.limit],
                         total=len(rows), blocked_by=blocked)


def menu(db: Session, owner: UUID, restaurant_id: str, filters: Filters) -> Menu:
    info = restaurant(db, restaurant_id)
    profile = db.get(UserProfile, owner)
    budget = profile.budget if filters.max_budget is None else filters.max_budget
    empty = _menu(info, profile, budget)
    if not info.is_open or info.city != (filters.city or profile.city):
        return empty
    rows = _matches(db, profile, filters, budget, restaurant_id)
    if not rows:
        return empty
    result = rows[0]
    result.dishes = result.dishes[filters.offset:filters.offset + filters.limit]
    return result
