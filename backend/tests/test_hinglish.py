"""Regression tests for Phase B Hinglish support and Phase A reply formatting."""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.app.agent import hinglish, workflow
from backend.app.schemas.suggestions import WeatherSnapshot


class FakeSession:
    def __init__(self, responses: dict[str, dict] | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.responses = responses or {}

    async def call_tool(self, name: str, args: dict):
        self.calls.append((name, args))
        payload = self.responses.get(name, {})
        if callable(payload):
            payload = payload(args)
        return SimpleNamespace(isError=False, structuredContent=payload)


def _run_flow(session: FakeSession, text: str, *, memory: dict | None = None, phase: str = "normal",
              pending: dict | None = None, tools: set[str] | None = None) -> tuple[str, dict, dict, list]:
    mem = memory if memory is not None else {}
    pend = pending if pending is not None else {}
    flow = workflow.Workflow(
        session,
        tools or {"search_restaurants", "get_menu", "view_cart", "add_to_cart",
                  "replace_cart_item", "clear_cart", "preview_order", "place_order",
                  "list_orders", "track_order", "cancel_order"},
        mem,
        phase,
        pend,
        text,
        None,
        lambda k, d: None,
        False,
        profile_city="Bengaluru",
    )
    with patch("backend.app.agent.workflow.provider.extract", side_effect=AssertionError("Zero extra LLM calls")):
        answer = asyncio.run(flow.run())
    return answer, mem, flow.pending, session.calls


def test_hinglish_discovery_budget_and_allergen() -> None:
    session = FakeSession({
        "search_restaurants": {
            "restaurants": [{
                "id": "R001", "name": "Dosa Hub", "cuisine": "South Indian",
                "dishes": [{"id": "D0001", "name": "Masala Dosa", "price": 180,
                            "eta_minutes": 20, "spice_level": 2, "rating": 4.6}],
            }]
        }
    })
    ans, mem, _, calls = _run_flow(session, "Mujhe 300 rupaye ke andar dosa chahiye.")
    assert "Masala Dosa" in ans and "Dosa Hub" in ans
    assert calls[0][0] == "search_restaurants"
    assert calls[0][1]["dish_name"] == "dosa"
    assert calls[0][1]["max_budget"] == 299

    session2 = FakeSession({
        "search_restaurants": {
            "restaurants": [{
                "id": "R002", "name": "Green Bowl", "cuisine": "Healthy",
                "dishes": [{"id": "D0002", "name": "Quinoa Salad", "price": 220,
                            "eta_minutes": 25, "spice_level": 1, "rating": 4.5}],
            }]
        }
    })
    ans2, _, _, calls2 = _run_flow(session2, "Peanut ke bina kuch dikhao.")
    assert "Quinoa Salad" in ans2
    assert "peanut" in calls2[0][1]["excluded_allergens"]


def test_hinglish_cheaper_and_milder_followups() -> None:
    offer = {"dish_id": "D0001", "restaurant_id": "R001", "name": "Spicy Dosa", "unit_price": 250, "spice_level": 4}
    session = FakeSession({
        "search_restaurants": {
            "restaurants": [{
                "id": "R001", "name": "Dosa Hub", "cuisine": "South Indian",
                "dishes": [{"id": "D0003", "name": "Plain Dosa", "price": 150,
                            "eta_minutes": 18, "spice_level": 1, "rating": 4.4}],
            }]
        }
    })
    ans, _, _, calls = _run_flow(session, "Isse sasta dikhao.", memory={"offer": offer})
    assert "Plain Dosa" in ans
    assert calls[0][1]["max_price"] == 249

    session2 = FakeSession({
        "search_restaurants": {
            "restaurants": [{
                "id": "R001", "name": "Dosa Hub", "cuisine": "South Indian",
                "dishes": [{"id": "D0004", "name": "Mild Dosa", "price": 200,
                            "eta_minutes": 18, "spice_level": 1, "rating": 4.4}],
            }]
        }
    })
    ans2, _, _, calls2 = _run_flow(session2, "Kam teekha wala chahiye.", memory={"offer": offer})
    assert "Mild Dosa" in ans2
    assert calls2[0][1]["max_spice"] == 3


def test_hinglish_quantity_and_clear_cart() -> None:
    session = FakeSession({
        "view_cart": {"restaurant_id": "R001", "items": [{"dish_id": "D0001", "name": "Masala Dosa", "quantity": 1, "unit_price": 150}], "total": 150},
        "get_menu": {"dishes": [{"id": "D0001", "name": "Masala Dosa"}]},
        "replace_cart_item": {"items": [{"dish_id": "D0001", "name": "Masala Dosa", "quantity": 2, "unit_price": 150}], "total": 300, "version": 2},
        "preview_order": {
            "confirmation_id": "conf-1", "binding": "b-1", "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            "restaurant_id": "R001", "restaurant": "Dosa Hub", "total": 300, "eta_minutes": 22,
            "eta_estimated": False, "additional_required": False,
            "items": [{"dish_id": "D0001", "name": "Masala Dosa", "quantity": 2, "unit_price": 150}],
        },
    })
    ans, _, pending, calls = _run_flow(session, "Do kar do.", memory={"dish_id": "D0001"})
    assert "300" in ans and pending.get("confirmation_id") == "conf-1"
    assert any(name == "replace_cart_item" and args["quantity"] == 2 for name, args in calls)

    session2 = FakeSession({"clear_cart": {"items": [], "total": 0, "version": 3}})
    ans2, _, _, calls2 = _run_flow(session2, "Cart khali kar do.")
    assert "khali" in ans2.lower()
    assert calls2 == [("clear_cart", {})]


def test_hinglish_confirm_reject_and_ambiguous_safety() -> None:
    pending = {
        "confirmation_id": "conf-123",
        "binding": "bind-123",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    # Explicit approval places order.
    session = FakeSession({"place_order": {"order_id": "ord-1", "status": "PLACED", "total": 300}})
    ans, _, new_pending, calls = _run_flow(session, "Haan, order confirm karo.", phase="awaiting_confirmation", pending=pending)
    assert "ord-1" in ans and new_pending == {}
    assert calls[0] == ("place_order", {"confirmation_id": "conf-123"})

    # Explicit negation stops checkout without calling place_order.
    session2 = FakeSession()
    ans2, _, new_pending2, calls2 = _run_flow(session2, "Nahi, order mat karo.", phase="awaiting_confirmation", pending=pending)
    assert "rok diya" in ans2.lower() and new_pending2 == {}
    assert calls2 == []

    # Approval without pending preview never places an order.
    session3 = FakeSession()
    ans3, _, _, calls3 = _run_flow(session3, "Haan, order confirm karo.")
    assert calls3 == [] and "pending" in ans3.lower()

    # Ambiguous reply asks again without placing order.
    session4 = FakeSession()
    ans4, _, _, calls4 = _run_flow(session4, "shayad", phase="awaiting_confirmation", pending=pending)
    assert calls4 == [] and "haan" in ans4.lower()


def test_hinglish_track_order() -> None:
    session = FakeSession({
        "list_orders": {"orders": [{"order_id": "ord-99"}]},
        "track_order": {"order_id": "ord-99", "status": "PREPARING", "history": [{"status": "PLACED"}, {"status": "PREPARING"}]},
    })
    ans, _, _, calls = _run_flow(session, "Mera order kahan hai?")
    assert "ord-99" in ans and "PREPARING" in ans
    assert calls[-1] == ("track_order", {"order_id": "ord-99"})


def test_contextual_reply_is_numbered_list_without_attribution() -> None:
    session = FakeSession({
        "search_restaurants": {
            "restaurants": [
                {
                    "id": "R001", "name": "Dosa Hub", "cuisine": "South Indian",
                    "dishes": [{"id": "D0001", "name": "Masala Dosa", "price": 180,
                                "eta_minutes": 20, "spice_level": 2, "rating": 4.6}],
                },
                {
                    "id": "R002", "name": "Urban Co", "cuisine": "Street Food",
                    "dishes": [{"id": "D0002", "name": "Pav Bhaji", "price": 140,
                                "eta_minutes": 25, "spice_level": 2, "rating": 4.5}],
                },
            ]
        }
    })
    rainy = WeatherSnapshot(
        temperature_c=23.0, condition="rainy", condition_label="Rain",
        weather_code=61, precipitation_mm=2.0, source="open-meteo", observed_at="2026-12-23T18:00",
    )
    with patch("backend.app.services.suggestions.fetch_weather", return_value=rainy):
        ans, _, _, _ = _run_flow(session, "What should I eat in this weather?")
    assert "1. Masala Dosa\n   Dosa Hub · ₹180 · ~20 min" in ans
    assert "2. Pav Bhaji\n   Urban Co · ₹140 · ~25 min" in ans
    assert "Open-Meteo" not in ans


def test_confirm_order_confusion_and_hinglish_followup() -> None:
    pending = {
        "confirmation_id": "conf-456",
        "binding": "bind-456",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    # 1. "confirm order" is explicit approval when preview is pending.
    s1 = FakeSession({"place_order": {"order_id": "ord-2", "status": "PLACED", "total": 250}})
    ans1, _, new_pend1, calls1 = _run_flow(s1, "confirm order", phase="awaiting_confirmation", pending=pending)
    assert "ord-2" in ans1 and new_pend1 == {}
    assert calls1 == [("place_order", {"confirmation_id": "conf-456"})]

    # 2. Confusion during checkout explains pending action and keeps preview alive.
    s2 = FakeSession()
    ans2, _, new_pend2, calls2 = _run_flow(s2, "what do you mean?", phase="awaiting_confirmation", pending=pending)
    assert calls2 == [] and new_pend2 == pending
    assert "confirmation" in ans2.lower() and "confirm order" in ans2.lower()

    # 3. Hinglish discovery suggests "ise add karo" instead of English "add that".
    s3 = FakeSession({
        "search_restaurants": {
            "restaurants": [{
                "id": "R001", "name": "Dosa Hub", "cuisine": "South Indian",
                "dishes": [{"id": "D0001", "name": "Masala Dosa", "price": 180,
                            "eta_minutes": 20, "spice_level": 2, "rating": 4.6}],
            }]
        }
    })
    ans3, _, _, _ = _run_flow(s3, "Mujhe 300 rupaye ke andar dosa chahiye.")
    assert "ise add karo" in ans3.lower()
    assert "add that" not in ans3.lower()

