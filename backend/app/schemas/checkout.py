from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, field_validator
from backend.app.guardrails.catalogue import normalize_allergens
from backend.app.schemas.account import Allergen, Budget, Diet

class Quantity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: Annotated[int, Field(strict=True, ge=1, le=99)]


class Selection(Quantity):
    dish_id: str = Field(min_length=1, max_length=5)
    diet: Diet | None = None
    excluded_allergens: list[Allergen] = Field(default_factory=list)
    max_budget: Budget | None = None
    _normalize = field_validator("excluded_allergens", mode="before")(normalize_allergens)


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str | None = Field(default=None, max_length=128)
    acknowledgement: str | None = Field(default=None, max_length=128)
