from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from backend.app.models.entities import Restaurant, Dish
from backend.app.models.checkout import OrderItem
from backend.app.schemas.checkout import Place
from backend.app.services import orders
from scripts.seed import seed


@pytest.fixture(scope="module", autouse=True)
def catalogue(database: Engine):
    seed(database)
    with Session(database) as db:
        for rid in ("R001", "R002"):
            r = db.get(Restaurant, rid)
            r.is_open = True
            r.city = "Bengaluru"
        for i, kind, allergens, jain in [(1,"veg",[],True),(2,"veg",["peanut"],False),
                                         (3,"egg",[],False),(4,"nonveg",[],False)]:
            d = db.get(Dish, f"D000{i}")
            d.veg_type, d.allergens, d.jain_friendly, d.price = kind, allergens, jain, 100
        db.commit()
    yield
    seed(database)


class Shopper:
    def __init__(self, client: TestClient, diet: str = "veg", budget: int = 2000, **prefs):
        self.client = client
        profile = dict(city="Bengaluru", allergens=[], diet=diet, budget=budget)
        self.header = {"Authorization": "Bearer " + client.post("/api/eval/token", json=profile | prefs).json()["token"]}

    def request(self, method: str, path: str, **data) -> dict:
        response = self.client.request(method, "/api/"+path, headers=self.header, json=data or None)
        return response.json()

    def add(self, q: int = 1, dish: str = "D0001", **restrictions) -> dict:
        return self.request("POST", "cart/items", quantity=q, dish_id=dish, **restrictions)

    def preview(self) -> str:
        return self.request("POST", "orders/preview")["confirmation_id"]

    def place(self, token: str, **ack) -> dict:
        return self.request("POST", "orders", confirmation_id=token, **ack)


def test_cart(client: TestClient) -> None:
    s = Shopper(client, budget=300)
    assert s.add(0).get("detail")
    assert s.add(100).get("detail")
    assert s.add(1, excluded_allergens=["peanuts"], max_budget=250)["version"] == 1
    assert s.add(dish="D0026")["code"] == "RESTAURANT_MISMATCH"
    assert s.add(dish="D0002")["code"] == "ALLERGEN_VIOLATION"
    assert s.add(max_budget=300)["code"] == "BUDGET_EXCEEDED"
    assert s.request("PUT","cart/items/D0001", dish_id="D0002",quantity=1)["code"] == "ALLERGEN_VIOLATION"
    assert s.add()["total"] == 200
    assert s.add()["code"] == "BUDGET_EXCEEDED"
    assert s.request("PATCH","cart/items/D0001",quantity=1)["total"] == 100
    assert s.request("DELETE","cart")["items"] == []
    s.add()
    replaced = s.request("PUT","cart/items/D0001", dish_id="D0002",quantity=2)
    assert [i["dish_id"] for i in replaced["items"]] == ["D0002"]
    s.request("PATCH","profile", allergens=["peanut"])
    assert s.request("POST","orders/preview")["code"] == "ALLERGEN_VIOLATION"
    assert s.request("DELETE","cart/items/D0002")["items"] == []


@pytest.mark.parametrize(("diet","dish","allowed"), [
    ("veg","D0003",False), ("jain","D0001",True), ("jain","D0002",False),
    ("eggetarian","D0003",True), ("eggetarian","D0004",False), ("nonveg","D0004",True)])
def test_diet(client: TestClient, diet: str, dish: str, allowed: bool) -> None:
    result = Shopper(client, diet).add(dish=dish)
    assert (result["total"] == 100 if allowed else result["code"] == "DIET_VIOLATION")


def test_availability(client: TestClient, database: Engine) -> None:
    assert Shopper(client, city="Delhi").add()["code"] == "CITY_MISMATCH"
    s = Shopper(client, "nonveg")
    s.add(diet="veg")
    assert s.add(dish="D0004", diet="nonveg")["code"] == "DIET_VIOLATION"
    token = s.preview()
    with Session(database) as db:
        r = db.get(Restaurant, "R001")
        r.is_open = False
        db.commit()
        try:
            assert s.place(token)["code"] == "RESTAURANT_CLOSED"
            assert s.add()["code"] == "RESTAURANT_CLOSED"
        finally:
            r.is_open = True
            db.commit()


def test_confirmations(client: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    s, other = Shopper(client), Shopper(client)
    assert s.request("POST","orders")["code"] == s.place("bad")["code"] == "CONFIRMATION_REQUIRED"
    s.add()
    token = s.preview()
    assert other.place(token)["code"] == "CONFIRMATION_REQUIRED"
    assert other.request("GET","cart")["items"] == []
    s.add()
    assert s.place(token)["code"] == "CONFIRMATION_STALE"
    token = s.preview()
    s.request("PATCH","profile", budget=2500)
    assert s.place(token)["code"] == "CONFIRMATION_STALE"
    token = s.preview()
    with Session(database) as db:
        dish = db.get(Dish, "D0001")
        dish.price = 101
        db.commit()
        try:
            assert s.place(token)["code"] == "CONFIRMATION_STALE"
        finally:
            dish.price = 100
            db.commit()
    later = orders.now() + timedelta(minutes=6)
    monkeypatch.setattr(orders, "now", lambda: later)
    assert s.place(token)["code"] == "CONFIRMATION_EXPIRED"


@pytest.mark.parametrize(("quantity","default","cap","extra"), [(20,2000,2000,False),(21,3000,3000,True),(1,100,200,True)])
def test_boundaries(client: TestClient, quantity: int, default: int, cap: int, extra: bool) -> None:
    s = Shopper(client, budget=default)
    s.add(quantity, max_budget=cap)
    token = s.preview()
    result = s.place(token)
    if extra:
        assert result["code"] == "ADDITIONAL_CONFIRMATION_REQUIRED"
        assert s.request("GET","orders") == []
        assert s.place(token, acknowledgement="wrong")["code"] == "ADDITIONAL_CONFIRMATION_REQUIRED"
        result = s.place(token, acknowledgement=result["acknowledgement"])
    assert result["status"] == "PLACED"
    assert s.place(token)["code"] == "CONFIRMATION_ALREADY_USED"
    assert s.request("GET","cart")["items"] == []


def test_checkout_rollback_and_race(client: TestClient, database: Engine) -> None:
    s = Shopper(client)
    s.add()
    token = s.preview()
    uid = UUID(s.request("GET","auth/me")["id"])

    def fail_snapshot(session, context, instances):
        if any(isinstance(item, OrderItem) for item in session.new):
            raise RuntimeError("simulated storage failure")

    with Session(database) as db:
        event.listen(db, "before_flush", fail_snapshot)
        with pytest.raises(RuntimeError, match="storage"):
            orders.place(db, uid, Place(confirmation_id=token))
    assert s.request("GET","orders") == []
    assert s.request("GET","cart")["total"] == 100
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(s.place, [token, token]))
    assert {r.get("code", r.get("status")) for r in results} == {"PLACED","CONFIRMATION_ALREADY_USED"}
    assert len(s.request("GET","orders")) == 1


@pytest.mark.parametrize("cancel_after", [0, 1, 2, 4])
def test_lifecycle(client: TestClient, monkeypatch: pytest.MonkeyPatch, cancel_after: int) -> None:
    stamp = datetime(2030,1,1,tzinfo=UTC)
    monkeypatch.setattr(orders, "now", lambda: stamp)
    monkeypatch.setenv("ORDER_STEP_SECONDS","10")
    s, other = Shopper(client), Shopper(client)
    s.add()
    order_id = s.place(s.preview())["order_id"]
    path = "orders/"+order_id
    assert other.request("GET",path)["code"] == other.request("POST",path+"/cancel")["code"] == "ORDER_NOT_FOUND"
    stamp += timedelta(seconds=cancel_after*10)
    monkeypatch.setenv("ORDER_STEP_SECONDS","999")
    response = s.request("POST",path+"/cancel")
    if cancel_after <= 1:
        assert response["status"] == "CANCELLED"
    else:
        assert response["code"] == "CANCELLATION_NOT_ALLOWED"
    stamp += timedelta(days=1)
    result = s.request("GET",path)
    states = [h["status"] for h in result["history"]]
    expected = list(orders.STATES[:cancel_after+1])+["CANCELLED"] if cancel_after <= 1 else list(orders.STATES)
    assert states == expected
    assert result["items"][0]["unit_price"] == 100


def test_advance_terminal_unit() -> None:
    from backend.app.models.checkout import Order
    for status in ("CANCELLED", "DELIVERED"):
        order = Order(status=status)
        orders.advance(None, order, datetime.now(UTC))
        assert order.status == status


def test_tracking_delays_and_catchup_history(client, monkeypatch):
    placed = datetime(2030, 1, 1, tzinfo=UTC)
    stamp = placed
    monkeypatch.setattr(orders, "now", lambda: stamp)
    monkeypatch.setenv("ORDER_STEP_SECONDS", "10")
    shopper = Shopper(client)
    shopper.add()
    path = "orders/" + shopper.place(shopper.preview())["order_id"]
    stamp = placed + timedelta(seconds=9)
    assert shopper.request("GET", path)["status"] == "PLACED"
    stamp = placed + timedelta(seconds=39)
    assert shopper.request("GET", path)["status"] == "OUT_FOR_DELIVERY"
    stamp = placed + timedelta(seconds=40)
    tracked = shopper.request("GET", path)
    assert tracked["status"] == "DELIVERED"
    assert [event["status"] for event in tracked["history"]] == list(orders.STATES)
    assert [datetime.fromisoformat(event["at"]) for event in tracked["history"]] == [
        placed + timedelta(seconds=i * 10) for i in range(5)]

def test_challenge_binding(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = datetime(2031, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(orders, "now", lambda: stamp)
    s = Shopper(client, budget=5000)
    s.add(22)
    token = s.preview()
    first = s.place(token)["acknowledgement"]
    another_preview = s.preview()
    assert s.place(another_preview, acknowledgement=first)["code"] == "ADDITIONAL_CONFIRMATION_REQUIRED"
    stamp += timedelta(seconds=61)
    assert s.place(token, acknowledgement=first)["code"] == "ADDITIONAL_CONFIRMATION_REQUIRED"
    fresh = s.place(token)["acknowledgement"]
    s.add()
    assert s.place(token, acknowledgement=fresh)["code"] == "CONFIRMATION_STALE"
    assert s.request("GET","orders") == []
