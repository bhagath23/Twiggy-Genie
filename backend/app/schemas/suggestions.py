"""Typed response schemas for time-of-day and weather-aware suggestions."""
from typing import Literal

from pydantic import BaseModel, ConfigDict

TimeSlot = Literal["breakfast", "lunch", "evening", "dinner", "late_night"]
WeatherCondition = Literal["rainy", "hot", "cool", "pleasant"]


class WeatherSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    temperature_c: float
    condition: WeatherCondition
    condition_label: str
    weather_code: int
    precipitation_mm: float = 0.0
    source: Literal["open-meteo"] = "open-meteo"
    observed_at: str | None = None


class ContextualPromptInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str
    slot: TimeSlot
    slot_label: str
    ist_time: str
    weather_available: bool
    weather: WeatherSnapshot | None = None
    cuisines: list[str]
    keywords: list[str]
    max_spice: int
    min_spice: int
    headline: str
    attribution: str | None = None


class DishSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    price: int
    eta_minutes: int
    rating: float
    spice_level: int
    reason: str
    prompt: str


class SuggestionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str
    slot: TimeSlot
    slot_label: str
    ist_time: str
    weather_available: bool
    weather: WeatherSnapshot | None = None
    headline: str
    attribution: str | None = None
    suggestions: list[DishSuggestion]
