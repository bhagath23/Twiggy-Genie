from typing import Annotated, Literal, Self
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.guardrails.catalogue import normalize_allergens
from backend.app.schemas.account import Allergen, City, Diet

Term = Annotated[str, Field(min_length=1, max_length=120)]
Money = Annotated[int, Field(ge=0, le=2147483647)]
Rating = Annotated[float, Field(ge=0, le=5)]
Spice = Annotated[int, Field(ge=0, le=5)]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    city: City | None = None
    restaurant_name: Term | None = None
    dish_name: Term | None = None
    cuisine: Term | None = None
    diet: Diet | None = None
    excluded_allergens: list[Allergen] = Field(default_factory=list)
    min_price: Money = 0
    max_price: Money | None = None
    max_budget: Money | None = None
    quantity: int = Field(default=1, ge=1, le=2147483647)
    min_restaurant_rating: Rating = 0
    min_dish_rating: Rating = 0
    min_spice: Spice = 0
    max_spice: Spice = 5
    max_eta: int | None = Field(default=None, ge=0, le=2147483647)
    sort: Literal["id", "price", "eta", "rating"] = "id"
    limit: int = Field(default=25, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=10000)

    _normalize = field_validator("excluded_allergens", mode="before")(normalize_allergens)

    @field_validator("city", mode="before")
    @classmethod
    def city_case(cls, value: object) -> object:
        return value.strip().title() if isinstance(value, str) else value

    @model_validator(mode="after")
    def ranges(self) -> Self:
        if self.min_spice > self.max_spice or (self.max_price is not None and self.min_price > self.max_price):
            raise ValueError("Invalid range")
        return self


class RestaurantInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    city: City
    cuisine: str
    rating: float
    is_open: bool


class DishInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    rating: float
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergens: list[Allergen]
    price: int
    prep_minutes: int
    spice_level: int


class Match(DishInfo):
    total_price: int
    eta_minutes: int


class Menu(RestaurantInfo):
    dishes: list[Match]
    eta_estimated: bool
    budget_increase_requires_approval: bool


class Results(BaseModel):
    restaurants: list[Menu]
    total: int


class SearchInput(Filters):
    restaurant_id: str | None = Field(default=None, min_length=1, max_length=4)
    explain_no_match: bool = False


class MatchBlockers(BaseModel):
    allergens: list[Allergen] = Field(default_factory=list)
    diets: list[Diet] = Field(default_factory=list)
    closed: bool = False


class SearchResults(Results):
    blocked_by: MatchBlockers | None = None
