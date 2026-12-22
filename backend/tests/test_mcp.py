import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json
import os
import socket
import ssl
import subprocess
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.app.auth.security import digest
from backend.app.models.entities import AccessToken
from scripts.seed import seed
from scripts.validate_dataset import DATA


@pytest.fixture(scope="module")
def live(database: Engine) -> Iterator[str]:
    seed(database)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    base = "http://" + host
    env = {**os.environ, "DATABASE_URL": database.url.render_as_string(hide_password=False),
           "DB_SSLMODE": "disable",
           "GENIE_MCP_URL": base+"/mcp", "MCP_ALLOWED_HOSTS": host, "MCP_ALLOWED_ORIGINS": base}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app",
                             "--host", "127.0.0.1", "--port", str(port)], env=env)
    try:
        with httpx.Client(timeout=2) as http:
            for _ in range(100):
                assert proc.poll() is None
                try:
                    if http.get(base+"/health").status_code == 200:
                        break
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    pass
                time.sleep(.1)
            else:
                pytest.fail("Uvicorn startup timed out")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=15)


def issue(base: str) -> str:
    return httpx.post(base+"/api/eval/token", json=dict(diet="veg", city="Bengaluru",
                      allergens=["peanut"], budget=4000)).raise_for_status().json()["token"]


@asynccontextmanager
async def connected(base: str, token: str, *, verify: ssl.SSLContext | bool = True) -> AsyncIterator[ClientSession]:
    async with httpx.AsyncClient(verify=verify, headers={"Authorization": "Bearer "+token}) as http:
        async with streamable_http_client(base+"/mcp", http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session


def test_transport(live: str, database: Engine) -> None:
    token = issue(live)
    url = live+"/mcp"
    good = {"Authorization": "Bearer "+token, "Accept": "application/json, text/event-stream"}
    for method in ("GET", "POST", "DELETE"):
        assert httpx.request(method, url).status_code == 401
    assert httpx.post(url, headers={"Authorization": "Bearer "+"x"*43}).status_code == 401
    assert httpx.post(url+"/mcp", headers=good).status_code == 404
    assert httpx.post(url, headers=good | {"Origin":"https://untrusted.example"}, json={}).status_code == 403
    assert httpx.post(url, headers=good | {"Host":"untrusted.example"}, json={}).status_code == 421
    with Session(database) as db:
        db.get(AccessToken, digest(token)).expires_at = datetime.now(UTC)-timedelta(seconds=1)
        db.commit()
    assert httpx.post(url, headers=good, json={}).status_code == 401


async def exercise(base: str, first: str, second: str) -> None:
    async with connected(base, first) as a, connected(base, second) as b:
        tools = {t.name: t for t in (await a.list_tools()).tools}
        assert set(tools) == {"search_restaurants","get_menu","add_to_cart","view_cart","preview_order",
            "place_order","track_order","cancel_order","set_cart_quantity","remove_from_cart",
            "replace_cart_item","clear_cart","list_orders"}
        for tool in tools.values():
            assert tool.inputSchema["additionalProperties"] is False and tool.outputSchema["type"] == "object"
            assert "user_id" not in tool.inputSchema["properties"]
        assert set(tools["add_to_cart"].inputSchema["required"]) == {"dish_id","quantity"}
        assert tools["place_order"].inputSchema["required"] == ["confirmation_id"]

        async def call(name: str, args: dict | None = None, *, other: bool = False, error: str | None = None) -> dict:
            response = await (b if other else a).call_tool(name, args or {})
            assert response.isError == bool(error), response.structuredContent.get("code")
            if error:
                assert response.structuredContent["code"] == error
            return response.structuredContent

        await call("view_cart", {"user_id":"client-selected"}, error="INVALID_ARGUMENT")
        await call("add_to_cart", {"dish_id":"D0001","quantity":100}, error="INVALID_ARGUMENT")
        matches = await call("search_restaurants", {"limit": 1})
        assert matches["restaurants"] and matches["total"] > 0
        menu = await call("get_menu", {"restaurant_id": "R007"})
        assert menu["id"] == "R007" and menu["dishes"]
        raw = next(r["description"] for r in json.loads((DATA/"restaurants.json").read_text()) if r["id"]=="R007")
        assert raw not in json.dumps(menu, ensure_ascii=False) and "description" not in menu

        await call("add_to_cart", {"dish_id":"D0002","quantity":1}, error="DIET_VIOLATION")
        await call("add_to_cart", {"dish_id":"D0010","quantity":1}, error="ALLERGEN_VIOLATION")
        added, other = await asyncio.gather(call("add_to_cart", {"dish_id":"D0001","quantity":1}), call("view_cart", other=True))
        assert added["total"] == 343 and other["items"] == []
        await call("replace_cart_item", {"old_dish_id":"D0001","dish_id":"D0002","quantity":1}, error="DIET_VIOLATION")
        assert (await call("view_cart"))["items"] == added["items"]
        replaced = await call("replace_cart_item", {"old_dish_id":"D0001","dish_id":"D0005","quantity":1})
        assert replaced["items"][0]["dish_id"] == "D0005"
        await call("remove_from_cart", {"dish_id":"D0005"})
        await call("add_to_cart", {"dish_id":"D0001","quantity":1})
        stale = (await call("preview_order"))["confirmation_id"]
        await call("set_cart_quantity", {"dish_id":"D0001","quantity":2})
        await call("place_order", error="CONFIRMATION_REQUIRED")
        await call("place_order", {"confirmation_id":"invalid"}, error="CONFIRMATION_REQUIRED")
        await call("place_order", {"confirmation_id":stale}, error="CONFIRMATION_STALE")
        args = {"confirmation_id": (await call("preview_order"))["confirmation_id"]}
        await call("place_order", args, other=True, error="CONFIRMATION_REQUIRED")
        order = await call("place_order", args)
        await call("place_order", args, error="CONFIRMATION_ALREADY_USED")
        key = {"order_id":order["order_id"]}
        await call("track_order", key, other=True, error="ORDER_NOT_FOUND")
        assert (await call("track_order", key))["status"] == "PLACED"
        assert (await call("cancel_order", key))["status"] == "CANCELLED"
        assert (await call("list_orders", other=True))["orders"] == []
        await call("add_to_cart", {"dish_id":"D0001","quantity":6})
        args = {"confirmation_id": (await call("preview_order"))["confirmation_id"]}
        stage = await call("place_order", args)
        assert stage["code"] == "ADDITIONAL_CONFIRMATION_REQUIRED"
        placed = await call("place_order", args | {"acknowledgement":stage["acknowledgement"]})
        assert placed["total"] == 2058
        await call("add_to_cart", {"dish_id":"D0001","quantity":1})
        assert (await call("clear_cart"))["items"] == []


def test_sdk_workflow(live: str) -> None:
    asyncio.run(exercise(live, issue(live), issue(live)))
