from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator

CENTERS = {"Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
           "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
           "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567)}
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Budget = Annotated[int, Field(strict=True, gt=0, le=2147483647)]
Allergen = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("allergens", mode="before", check_fields=False)
    @classmethod
    def normalize(cls, values: object) -> list[str]:
        if not isinstance(values, list) or len(values) > 32 or not all(isinstance(v, str) for v in values):
            raise ValueError("Expected a short list of allergen names")
        return list(dict.fromkeys(v.strip().lower().replace(" ", "_") for v in values))


class Credentials(Input):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=256)


class Preferences(Input):
    diet: Diet
    city: City
    budget: Budget
    allergens: list[Allergen]


class Update(Input):
    diet: Diet | None = None
    city: City | None = None
    budget: Budget | None = None
    allergens: list[Allergen] | None = None
    address: str | None = Field(default=None, min_length=1, max_length=500)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if any(getattr(self, k) is None for k in self.model_fields_set - {"address"}):
            raise ValueError("Explicit null allowed only for address")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Supply both coordinates")
        return self


class ProfileView(Preferences):
    model_config = ConfigDict(from_attributes=True)
    latitude: float
    longitude: float
    address: str | None
    estimated: bool
