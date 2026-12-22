from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.app.models.conversation import Turn
from evals.load import server
from scripts.seed import seed


def test_worker_restart_reconciles_incomplete_turn(database: Engine, monkeypatch) -> None:
    seed(database)
    monkeypatch.setenv("LOAD_MODEL_DELAY","30")
    rid=uuid4()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with server(database,"deterministic") as base:
            prefs={"city":"Bengaluru","diet":"veg","allergens":[],"budget":500}
            token=httpx.post(base+"/api/eval/token",json=prefs).raise_for_status().json()["token"]
            headers={"Authorization":"Bearer "+token}
            cid=httpx.post(base+"/api/conversations",headers=headers).raise_for_status().json()["id"]
            path=f"/api/conversations/{cid}/messages"
            original=pool.submit(httpx.post,base+path,headers=headers,
                                 json={"request_id":str(rid),"text":"Show my cart"},timeout=45)
            deadline=monotonic()+15
            while monotonic()<deadline:
                with Session(database) as db:
                    phase=db.scalar(select(Turn.status).where(Turn.request_id==rid))
                if phase=="running":
                    break
                sleep(.1)
            else:
                raise AssertionError("No durable running turn before shutdown")
        # Forced process termination closes the advisory-lock connection.
        try:
            original.result(timeout=10)
        except httpx.TransportError:
            pass
    with server(database,"deterministic") as base:
        response=httpx.post(base+path,headers=headers,timeout=20,
                            json={"request_id":str(uuid4()),"text":"Show my cart"}).raise_for_status()
        assert "after an interrupted turn" in response.text
        assert "view_cart" in response.text and "list_orders" in response.text
        assert "order_placed" not in response.text
    with Session(database) as db:
        assert db.scalar(select(Turn.status).where(Turn.request_id==rid))=="reconciled"

def test_pool_exhaustion_returns_retryable_503(database: Engine) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from backend.app.db.session import db_session
    from backend.app.main import app

    constrained = create_engine(database.url, pool_size=1, max_overflow=0, pool_timeout=.1)

    def session():
        with Session(constrained) as db:
            yield db

    app.dependency_overrides[db_session] = session
    try:
        with TestClient(app) as client:
            with constrained.connect():
                response = client.get("/api/cart",headers={"Authorization":"Bearer "+"x"*43})
                assert response.status_code==503
                assert response.headers["Retry-After"]=="1"
                assert response.json()["code"]=="DATABASE_UNAVAILABLE"
            response = client.get("/api/cart",headers={"Authorization":"Bearer "+"x"*43})
            assert response.status_code==401
    finally:
        del app.dependency_overrides[db_session]
        constrained.dispose()
