from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.app.guardrails.catalogue import diet_allows
from backend.app.models.entities import Dish, Restaurant, User, UserProfile
from backend.app.schemas.catalogue import Filters
from backend.app.services.catalogue import search
from backend.app.services.delivery import Delivery, haversine_km
from scripts.seed import seed


@pytest.mark.parametrize(("diet", "allowed"), [
    ("veg", [True, True, False, False]), ("jain", [True, False, False, False]),
    ("eggetarian", [True, True, True, False]), ("nonveg", [True]*4),
])
def test_diets(diet: str, allowed: list[bool]) -> None:
    cases = [("veg", True), ("veg", False), ("egg", False), ("nonveg", False)]
    assert [diet_allows(diet, kind, jain) for kind, jain in cases] == allowed


def test_eta(monkeypatch: pytest.MonkeyPatch) -> None:
    assert haversine_km(12, 77, 12, 77) == 0
    assert haversine_km(0, 179.5, 0, -179.5) == pytest.approx(111.195, abs=.001)
    assert Delivery(1.2, 25).travel_minutes(1) == 3
    monkeypatch.setenv("DELIVERY_SPEED_KMH", "60")
    monkeypatch.setenv("ROAD_DISTANCE_MULTIPLIER", "1.5")
    assert Delivery.configured().travel_minutes(2) == 3


def test_controlled_constraints(database: Engine) -> None:
    with Session(database) as db:  # Roll back synthetic fixtures together.
        uid = uuid4()
        db.add(User(id=uid))
        db.add(Restaurant(id="T001", name="Test Cafe", cuisine="Test Cuisine", city="Delhi",
                          rating=4, is_open=True, open_hours="00:00-00:01", lat=28, lng=77, price_band=1))
        db.flush()
        db.add(UserProfile(user_id=uid, city="Delhi", latitude=28, longitude=77, estimated=False,
                           diet="veg", allergens=["peanut"], budget=100))
        for i, (price, spice, diet, allergens) in enumerate([
            (50, 0, "veg", []), (100, 5, "veg", ["soy"]), (10, 0, "egg", []),
            (20, 0, "veg", ["peanut"])]):
            db.add(Dish(id=f"T000{i}", name="Fixture dish", restaurant_id="T001", price=price,
                        rating=4, prep_minutes=10, spice_level=spice, veg_type=diet,
                        allergens=allergens, jain_friendly=False))
        db.flush()

        def ids(**kwargs: object) -> list[str]:
            result = search(db, uid, Filters(restaurant_name="test cafe", **kwargs))
            return [d.id for r in result.restaurants for d in r.dishes]

        assert ids(diet="nonveg") == ["T0000", "T0001"]
        assert ids(max_price=50, min_spice=1) == []
        assert ids(quantity=2, max_spice=0, max_eta=10) == ["T0000"]
        assert ids(quantity=3) == []
        assert ids(min_price=51) == ["T0001"]
        assert ids(excluded_allergens=["soy"]) == ["T0000"]
        assert ids(min_dish_rating=4.1) == ids(min_restaurant_rating=4.1) == ids(max_eta=9) == []
        result = search(db, uid, Filters(restaurant_name="TEST C", dish_name="TURE DIS",
                                         quantity=3, max_budget=150)).restaurants[0]
        assert result.budget_increase_requires_approval and not result.eta_estimated
        assert result.dishes[0].total_price == 150 and result.dishes[0].eta_minutes == 10
        assert db.get(UserProfile, uid).budget == 100


def test_catalogue_http(client: TestClient, database: Engine) -> None:
    seed(database)
    base = "/api/restaurants"
    for path in (base, base+"/R007", base+"/R007/menu"):
        assert client.get(path).status_code == 401
    prefs = {"city": "Bengaluru", "diet": "nonveg", "allergens": [], "budget": 1500}
    token = client.post("/api/eval/token", json=prefs).json()["token"]
    headers = {"Authorization": "Bearer "+token}

    def get(path: str = "", **params: object):
        return client.get(base+path, headers=headers, params=params)

    full = get(sort="price").json()["restaurants"]
    assert len(full) > 1
    assert all(r["city"] == "Bengaluru" and r["is_open"] and r["eta_estimated"] for r in full)
    assert full == sorted(full, key=lambda r: (r["dishes"][0]["price"], r["id"]))
    assert get(sort="price", limit=1, offset=1).json()["restaurants"] == full[1:2]
    r = full[0]
    d = r["dishes"][0]
    exact = get(restaurant_name=r["name"].swapcase(), dish_name=d["name"], cuisine=r["cuisine"].lower()).json()
    assert r["id"] in {v["id"] for v in exact["restaurants"]}
    assert get(cuisine="imaginary").json()["total"] == 0
    assert get(city="pune", dish_name="paneer biryani").json()["total"] == 0
    assert all(v["city"] == "Pune" for v in get(city="pune").json()["restaurants"])
    dishes = get("/"+r["id"]+"/menu", excluded_allergens=["Peanuts", "tree nuts"]).json()["dishes"]
    assert dishes and all(set(v["allergens"]).isdisjoint({"peanut","tree_nut"}) for v in dishes)
    for params in ({"excluded_allergens":"unknown"}, {"limit":51}, {"min_price":10,"max_price":2},
                   {"quantity":0}, {"min_spice":6}, {"sort":"random"}):
        assert get(**params).status_code == 422
    assert get("/R999").status_code == get("/R999/menu").status_code == 404
    info = get("/R007").json()
    assert set(info) == {"id","name","rating","city","cuisine","is_open"}
    with Session(database) as db:
        from sqlalchemy import select
        closed = db.scalars(select(Restaurant).where(Restaurant.city=="Bengaluru", ~Restaurant.is_open)).first()
        assert get("/"+closed.id+"/menu").json()["dishes"] == []
        assert closed.id not in {v["id"] for v in full}
    assert client.get("/docs").status_code == 200
