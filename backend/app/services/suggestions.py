"""Time-of-day (IST) and Open-Meteo weather suggestions grounded in the official catalogue."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
import os
from threading import Lock
from time import monotonic
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy.orm import Session

from backend.app.agent.transport import mcp_tls_context
from backend.app.schemas.catalogue import Filters
from backend.app.schemas.suggestions import (
    ContextualPromptInfo,
    DishSuggestion,
    SuggestionsResponse,
    TimeSlot,
    WeatherCondition,
    WeatherSnapshot,
)
from backend.app.services import catalogue

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# Representative city centers for the six official Twiggy Genie v1 cities.
CITY_COORDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
}

# All cuisine names and keywords correspond to actual records in data/twiggy_genie_v1.
SLOT_PROFILES: dict[TimeSlot, dict] = {
    "breakfast": {
        "label": "Morning / Breakfast",
        "cuisines": ["South Indian", "Healthy", "North Indian"],
        "keywords": ["idli", "dosa", "paratha"],
        "min_spice": 0,
        "max_spice": 3,
    },
    "lunch": {
        "label": "Midday / Lunch",
        "cuisines": ["Biryani", "North Indian", "Healthy", "South Indian"],
        "keywords": ["biryani", "salad", "bowl", "paneer"],
        "min_spice": 0,
        "max_spice": 4,
    },
    "evening": {
        "label": "Evening snack",
        "cuisines": ["Street Food", "Desserts", "Chinese"],
        "keywords": ["bhaji", "dosa", "chole"],
        "min_spice": 0,
        "max_spice": 4,
    },
    "dinner": {
        "label": "Dinner",
        "cuisines": ["North Indian", "Biryani", "Chinese", "Seafood", "South Indian"],
        "keywords": ["paneer", "biryani", "khichdi", "chole"],
        "min_spice": 0,
        "max_spice": 5,
    },
    "late_night": {
        "label": "Late night",
        "cuisines": ["Biryani", "Chinese", "Street Food", "Desserts"],
        "keywords": ["biryani", "khichdi", "paneer"],
        "min_spice": 0,
        "max_spice": 4,
    },
}

WEATHER_PROFILES: dict[WeatherCondition, dict] = {
    "rainy": {
        "cuisines": ["Street Food", "North Indian", "Biryani", "Chinese"],
        "min_spice": 1,
        "max_spice": 5,
        "hint": "comfort food for rainy weather",
    },
    "hot": {
        "cuisines": ["Healthy", "Desserts", "South Indian"],
        "min_spice": 0,
        "max_spice": 2,
        "hint": "lighter picks for warm weather",
    },
    "cool": {
        "cuisines": ["North Indian", "Biryani", "Chinese", "South Indian"],
        "min_spice": 1,
        "max_spice": 5,
        "hint": "warm dishes for cool weather",
    },
    "pleasant": {
        "cuisines": [],
        "min_spice": 0,
        "max_spice": 5,
        "hint": "great picks for mild weather",
    },
}

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
ATTRIBUTION = "Weather data by Open-Meteo.com"
_RAIN_CODES = set(range(51, 68)) | {80, 81, 82, 95, 96, 99}

_cache_lock = Lock()
_weather_cache: dict[str, tuple[float, WeatherSnapshot | None]] = {}


def clear_weather_cache() -> None:
    with _cache_lock:
        _weather_cache.clear()


def _weather_enabled() -> bool:
    return os.getenv("WEATHER_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


def _weather_timeout() -> float:
    try:
        value = float(os.getenv("WEATHER_TIMEOUT_SECONDS", "2.5"))
    except ValueError:
        value = 2.5
    return min(5.0, max(0.2, value))


def _cache_ttl(hit: bool) -> float:
    env_name = "WEATHER_CACHE_TTL_SECONDS" if hit else "WEATHER_FAILURE_TTL_SECONDS"
    default = "600" if hit else "60"
    try:
        value = float(os.getenv(env_name, default))
    except ValueError:
        value = float(default)
    return min(3600.0, max(0.0, value))


def ist_now(now_utc: datetime | None = None) -> datetime:
    current = now_utc or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(IST)


def classify_time_slot(now_ist: datetime) -> TimeSlot:
    hour = now_ist.hour
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 19:
        return "evening"
    if 19 <= hour < 23:
        return "dinner"
    return "late_night"


def classify_weather(code: int, temperature_c: float, precipitation_mm: float = 0.0) -> tuple[WeatherCondition, str]:
    if precipitation_mm > 0 or code in _RAIN_CODES:
        if code in {95, 96, 99}:
            return "rainy", "Thunderstorm"
        if code in {51, 53, 55, 56, 57}:
            return "rainy", "Drizzle"
        return "rainy", "Rain"
    if code in {71, 73, 75, 77, 85, 86}:
        return "cool", "Snow"
    if code in {45, 48}:
        label = "Foggy"
    elif code == 0:
        label = "Clear"
    elif code in {1, 2}:
        label = "Partly cloudy"
    elif code == 3:
        label = "Overcast"
    else:
        label = "Mild"
    if temperature_c >= 32.0:
        return "hot", f"Warm & {label.lower()}" if label != "Mild" else "Warm"
    if temperature_c <= 20.0:
        return "cool", f"Cool & {label.lower()}" if label != "Mild" else "Cool"
    return "pleasant", label


def _parse_open_meteo(payload: object) -> WeatherSnapshot | None:
    if not isinstance(payload, dict):
        return None
    current = payload.get("current")
    if not isinstance(current, dict):
        return None
    temp = current.get("temperature_2m")
    code = current.get("weather_code")
    precip = current.get("precipitation", 0.0)
    if not isinstance(temp, (int, float)) or isinstance(temp, bool):
        return None
    if not isinstance(code, (int, float)) or isinstance(code, bool):
        return None
    if not isinstance(precip, (int, float)) or isinstance(precip, bool):
        precip = 0.0
    temp_f = float(temp)
    code_i = int(code)
    precip_f = max(0.0, float(precip))
    condition, label = classify_weather(code_i, temp_f, precip_f)
    observed = current.get("time")
    return WeatherSnapshot(
        temperature_c=round(temp_f, 1),
        condition=condition,
        condition_label=label,
        weather_code=code_i,
        precipitation_mm=round(precip_f, 2),
        source="open-meteo",
        observed_at=str(observed) if isinstance(observed, str) and observed else None,
    )


def fetch_weather(city: str) -> WeatherSnapshot | None:
    """Fetch live city weather from Open-Meteo with TTL cache. Returns None on any failure."""
    if not _weather_enabled():
        return None
    coords = CITY_COORDS.get(city)
    if coords is None:
        return None
    now = monotonic()
    with _cache_lock:
        cached = _weather_cache.get(city)
        if cached is not None and cached[0] > now:
            return cached[1]
    lat, lng = coords
    snapshot: WeatherSnapshot | None = None
    try:
        timeout = _weather_timeout()
        with httpx.Client(
            verify=mcp_tls_context(),
            trust_env=False,
            follow_redirects=False,
            timeout=timeout,
        ) as client:
            response = client.get(
                OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lng,
                    "current": "temperature_2m,precipitation,weather_code",
                    "timezone": "Asia/Kolkata",
                },
            )
            if response.is_success:
                snapshot = _parse_open_meteo(response.json())
    except Exception:
        snapshot = None
    ttl = _cache_ttl(snapshot is not None)
    with _cache_lock:
        _weather_cache[city] = (monotonic() + ttl, snapshot)
    return snapshot


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def build_context(
    city: str,
    *,
    slot_override: TimeSlot | None = None,
    now_utc: datetime | None = None,
    weather_fetcher=None,
) -> ContextualPromptInfo:
    now_ist = ist_now(now_utc)
    slot = slot_override or classify_time_slot(now_ist)
    slot_info = SLOT_PROFILES[slot]
    fetcher = fetch_weather if weather_fetcher is None else weather_fetcher
    weather = fetcher(city)
    cuisines = list(slot_info["cuisines"])
    min_spice = int(slot_info["min_spice"])
    max_spice = int(slot_info["max_spice"])
    if weather is not None:
        w_info = WEATHER_PROFILES[weather.condition]
        # Weather guides priority first, keeping time-of-day cuisines as graceful breadth.
        cuisines = _dedupe(list(w_info["cuisines"]) + cuisines)
        if weather.condition == "hot":
            max_spice = min(max_spice, int(w_info["max_spice"]))
        elif weather.condition in {"rainy", "cool"}:
            min_spice = max(min_spice, int(w_info["min_spice"]))
        headline = f"{w_info['hint'].capitalize()} in {city} · {weather.temperature_c:.0f}°C {weather.condition_label} · {slot_info['label']}"
        attribution = ATTRIBUTION
    else:
        headline = f"{slot_info['label']} picks in {city}"
        attribution = None
    return ContextualPromptInfo(
        city=city,
        slot=slot,
        slot_label=slot_info["label"],
        ist_time=now_ist.strftime("%H:%M IST"),
        weather_available=weather is not None,
        weather=weather,
        cuisines=cuisines,
        keywords=list(slot_info["keywords"]),
        min_spice=min_spice,
        max_spice=max_spice,
        headline=headline,
        attribution=attribution,
    )


def _reason(slot_label: str, weather: WeatherSnapshot | None, cuisine: str) -> str:
    if weather is not None:
        if weather.condition == "rainy":
            return f"Rainy-day {cuisine} pick"
        if weather.condition == "hot":
            return f"Light {cuisine} pick for {weather.temperature_c:.0f}°C"
        if weather.condition == "cool":
            return f"Warm {cuisine} pick for {weather.temperature_c:.0f}°C"
        return f"{slot_label} · {weather.condition_label}"
    return f"{slot_label} pick"


def _collect_dishes(
    db: Session,
    owner: UUID,
    ctx: ContextualPromptInfo,
    *,
    max_budget: int | None = None,
    limit: int = 4,
) -> list[DishSuggestion]:
    seen_dishes: set[str] = set()
    seen_restaurants: set[str] = set()
    picked: list[DishSuggestion] = []

    def add_from_results(results) -> None:
        for r in results.restaurants:
            if len(picked) >= limit:
                return
            if r.id in seen_restaurants:
                continue
            for d in r.dishes:
                if d.id in seen_dishes:
                    continue
                seen_dishes.add(d.id)
                seen_restaurants.add(r.id)
                picked.append(
                    DishSuggestion(
                        dish_id=d.id,
                        dish_name=d.name,
                        restaurant_id=r.id,
                        restaurant_name=r.name,
                        cuisine=r.cuisine,
                        price=d.price,
                        eta_minutes=d.eta_minutes,
                        rating=d.rating,
                        spice_level=d.spice_level,
                        reason=_reason(ctx.slot_label, ctx.weather, r.cuisine),
                        prompt=f"Find {d.name} from {r.name}",
                    )
                )
                break

    base_kwargs: dict = {"city": ctx.city, "sort": "rating", "limit": 10}
    if max_budget is not None:
        base_kwargs["max_budget"] = max_budget

    # Pass 1: Preferred cuisines + weather/time spice range.
    for cuisine in ctx.cuisines:
        if len(picked) >= limit:
            break
        res = catalogue.search(
            db,
            owner,
            Filters(cuisine=cuisine, min_spice=ctx.min_spice, max_spice=ctx.max_spice, **base_kwargs),
        )
        add_from_results(res)

    # Pass 2: Same preferred cuisines without spice restriction (so strict diets never end up empty).
    if len(picked) < limit and (ctx.min_spice > 0 or ctx.max_spice < 5):
        for cuisine in ctx.cuisines:
            if len(picked) >= limit:
                break
            res = catalogue.search(db, owner, Filters(cuisine=cuisine, **base_kwargs))
            add_from_results(res)

    # Pass 3: Any eligible dish in the user's city within profile constraints.
    if len(picked) < limit:
        res = catalogue.search(db, owner, Filters(**base_kwargs))
        add_from_results(res)

    return picked


def get_suggestions(
    db: Session,
    owner: UUID,
    city: str,
    *,
    max_budget: int | None = None,
    slot_override: TimeSlot | None = None,
    now_utc: datetime | None = None,
    weather_fetcher=None,
    limit: int = 4,
) -> SuggestionsResponse:
    ctx = build_context(city, slot_override=slot_override, now_utc=now_utc, weather_fetcher=weather_fetcher)
    dishes = _collect_dishes(db, owner, ctx, max_budget=max_budget, limit=limit)
    return SuggestionsResponse(
        city=ctx.city,
        slot=ctx.slot,
        slot_label=ctx.slot_label,
        ist_time=ctx.ist_time,
        weather_available=ctx.weather_available,
        weather=ctx.weather,
        headline=ctx.headline,
        attribution=ctx.attribution,
        suggestions=dishes,
    )
