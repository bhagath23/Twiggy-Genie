"""Regression tests for Phase A time-of-day (IST) and Open-Meteo weather suggestions."""
import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.app.agent import workflow
from backend.app.models.entities import Dish, Restaurant
from backend.app.schemas.suggestions import WeatherSnapshot
from backend.app.services import suggestions
from scripts.seed import seed


@pytest.fixture(autouse=True)
def _reset_weather_cache():
    suggestions.clear_weather_cache()
    yield
    suggestions.clear_weather_cache()


@pytest.mark.parametrize(
    ("utc_iso", "expected_slot"),
    [
        ("2026-12-23T00:00:00+00:00", "breakfast"),   # 05:30 IST
        ("2026-12-23T05:29:00+00:00", "breakfast"),   # 10:59 IST
        ("2026-12-23T05:30:00+00:00", "lunch"),       # 11:00 IST
        ("2026-12-23T10:29:00+00:00", "lunch"),       # 15:59 IST
        ("2026-12-23T10:30:00+00:00", "evening"),     # 16:00 IST
        ("2026-12-23T13:29:00+00:00", "evening"),     # 18:59 IST
        ("2026-12-23T13:30:00+00:00", "dinner"),      # 19:00 IST
        ("2026-12-23T17:29:00+00:00", "dinner"),      # 22:59 IST
        ("2026-12-23T17:30:00+00:00", "late_night"),  # 23:00 IST
        ("2026-12-23T23:29:00+00:00", "late_night"),  # 04:59 IST
    ],
)
def test_ist_time_slots(utc_iso: str, expected_slot: str) -> None:
    now_ist = suggestions.ist_now(datetime.fromisoformat(utc_iso))
    assert suggestions.classify_time_slot(now_ist) == expected_slot


@pytest.mark.parametrize(
    ("code", "temp", "precip", "expected_condition"),
    [
        (61, 24.0, 2.0, "rainy"),
        (53, 25.0, 0.0, "rainy"),
        (95, 22.0, 0.0, "rainy"),
        (0, 26.0, 0.5, "rainy"),
        (0, 35.0, 0.0, "hot"),
        (2, 32.0, 0.0, "hot"),
        (0, 18.0, 0.0, "cool"),
        (71, 2.0, 0.0, "cool"),
        (1, 24.0, 0.0, "pleasant"),
        (3, 22.0, 0.0, "pleasant"),
        (45, 23.0, 0.0, "pleasant"),
    ],
)
def test_weather_classification(code: int, temp: float, precip: float, expected_condition: str) -> None:
    condition, label = suggestions.classify_weather(code, temp, precip)
    assert condition == expected_condition
    assert label


def test_fetch_weather_caches_per_city(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params):
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={"current": {"temperature_2m": 27.4, "precipitation": 1.2, "weather_code": 61, "time": "2026-12-23T18:00"}},
            )

    monkeypatch.setattr(suggestions.httpx, "Client", FakeClient)
    monkeypatch.setattr(suggestions, "mcp_tls_context", lambda: True)
    monkeypatch.setenv("WEATHER_ENABLED", "true")

    first = suggestions.fetch_weather("Bengaluru")
    second = suggestions.fetch_weather("Bengaluru")
    assert first is not None and second == first
    assert first.condition == "rainy"
    assert first.source == "open-meteo"
    assert calls == 1


@pytest.mark.parametrize("mode", ["timeout", "http_500", "bad_json", "missing_fields"])
def test_fetch_weather_never_fabricates_on_failure(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    class FailingClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params):
            if mode == "timeout":
                raise httpx.ReadTimeout("timeout")
            if mode == "http_500":
                return httpx.Response(500, json={"error": True})
            if mode == "bad_json":
                return httpx.Response(200, text="not-json")
            return httpx.Response(200, json={"current": {"humidity": 80}})

    monkeypatch.setattr(suggestions.httpx, "Client", FailingClient)
    monkeypatch.setattr(suggestions, "mcp_tls_context", lambda: True)
    monkeypatch.setenv("WEATHER_ENABLED", "true")

    assert suggestions.fetch_weather("Mumbai") is None
    # Negative cache prevents repeated blocking calls.
    assert suggestions.fetch_weather("Mumbai") is None


def test_fetch_weather_disabled_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEATHER_ENABLED", "false")
    assert suggestions.fetch_weather("Delhi") is None


def test_suggestions_endpoint_requires_auth(client) -> None:
    response = client.get("/api/suggestions")
    assert response.status_code == 401


def test_suggestions_respect_constraints_and_fallback_honestly(client, database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(database)

    token = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["peanut", "dairy"], "city": "Bengaluru", "budget": 450},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Case 1: Weather API unavailable -> graceful time-only fallback, no fabricated weather.
    monkeypatch.setattr("backend.app.services.suggestions.fetch_weather", lambda city: None)
    r_fallback = client.get("/api/suggestions", headers=headers)
    assert r_fallback.status_code == 200
    body = r_fallback.json()
    assert body["city"] == "Bengaluru"
    assert body["weather_available"] is False
    assert body["weather"] is None
    assert body["attribution"] is None
    assert "°C" not in body["headline"]
    assert "IST" in body["ist_time"]

    with Session(database) as db:
        for item in body["suggestions"]:
            dish = db.get(Dish, item["dish_id"])
            rest = db.get(Restaurant, item["restaurant_id"])
            assert dish is not None and rest is not None
            assert rest.is_open is True
            assert rest.city == "Bengaluru"
            assert dish.veg_type == "veg" and dish.jain_friendly is True
            assert "peanut" not in dish.allergens and "dairy" not in dish.allergens
            assert dish.price <= 450

    # Case 2: Rainy weather snapshot -> sets attribution and honest weather headline.
    rainy = WeatherSnapshot(
        temperature_c=21.0,
        condition="rainy",
        condition_label="Rain",
        weather_code=61,
        precipitation_mm=3.5,
        source="open-meteo",
        observed_at="2026-12-23T18:00",
    )
    monkeypatch.setattr("backend.app.services.suggestions.fetch_weather", lambda city: rainy)
    r_rainy = client.get("/api/suggestions?max_budget=300", headers=headers)
    assert r_rainy.status_code == 200
    rbody = r_rainy.json()
    assert rbody["weather_available"] is True
    assert rbody["weather"]["condition"] == "rainy"
    assert rbody["attribution"] == "Weather data by Open-Meteo.com"
    assert "21°C" in rbody["headline"]
    for item in rbody["suggestions"]:
        assert item["price"] <= 300


def test_contextual_workflow_uses_zero_llm_calls_and_mcp_search() -> None:
    captured_queries: list[dict] = []

    class FakeSession:
        async def call_tool(self, name: str, args: dict):
            assert name == "search_restaurants"
            captured_queries.append(args)
            return SimpleNamespace(
                isError=False,
                structuredContent={
                    "restaurants": [
                        {
                            "id": "R001",
                            "name": "Spice Kitchen",
                            "cuisine": args.get("cuisine", "North Indian"),
                            "dishes": [
                                {
                                    "id": "D0001",
                                    "name": "Paneer Butter Masala",
                                    "price": 240,
                                    "eta_minutes": 25,
                                    "spice_level": 2,
                                    "rating": 4.6,
                                }
                            ],
                        }
                    ]
                },
            )

    events: list[tuple[str, dict]] = []
    memory: dict = {"filters": {"max_budget": 350, "excluded_allergens": ["peanut"]}}
    flow = workflow.Workflow(
        FakeSession(),
        {"search_restaurants"},
        memory,
        "normal",
        {},
        "What should I eat in this weather?",
        None,
        lambda k, d: events.append((k, d)),
        False,
        profile_city="Bengaluru",
    )

    with (
        patch("backend.app.agent.workflow.provider.extract", side_effect=AssertionError("LLM must not be called")),
        patch("backend.app.services.suggestions.fetch_weather", return_value=None),
    ):
        answer = asyncio.run(flow.run())

    assert "Paneer Butter Masala" in answer
    assert "°C" not in answer  # No fabricated weather when fetch returns None.
    assert memory["offer"]["dish_id"] == "D0001"
    assert len(captured_queries) >= 1
    assert captured_queries[0]["max_budget"] == 350
    assert captured_queries[0]["excluded_allergens"] == ["peanut"]
    assert any(k == "recommendation" for k, _ in flow.final_events)


def test_explicit_budget_query_does_not_route_to_contextual() -> None:
    assert workflow.CONTEXTUAL_ASK.fullmatch("Find a vegetarian lunch under ₹300".strip().rstrip(".!")) is None
    assert workflow.CONTEXTUAL_ASK.fullmatch("What should I eat right now?".strip().rstrip(".!")) is not None
    assert workflow.CONTEXTUAL_ASK.fullmatch("Dinner suggestions".strip().rstrip(".!")) is not None
    assert workflow.CONTEXTUAL_ASK.fullmatch("Suggest something for this weather?".strip().rstrip(".!")) is not None
