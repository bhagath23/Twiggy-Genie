"""Official MCP tool definitions backed by the existing commerce services."""
from collections.abc import Callable
from dataclasses import dataclass
import json
from uuid import UUID

import anyio
from mcp import types
from mcp.server import Server
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from backend.app.db.session import engine
from backend.app.mcp import contracts as c
from backend.app.schemas.catalogue import Menu, SearchInput, SearchResults
from backend.app.schemas.checkout import Selection
from backend.app.services import catalogue, orders
from backend.app.services.cart import Basket, CommerceError

server = Server("Twiggy Genie")


@dataclass(frozen=True)
class Operation:
    description: str
    inputs: type[BaseModel]
    outputs: TypeAdapter
    execute: Callable


def operation(description: str, inputs: type[BaseModel], outputs: object, fn: Callable) -> Operation:
    return Operation(description, inputs, TypeAdapter(outputs), fn)


def remove(db: Session, owner: UUID, args: c.DishInput) -> dict:
    cart = Basket(db, owner)
    cart.remove(args.dish_id)
    return cart.finish(validate=False)


def clear(db: Session, owner: UUID, args: c.Empty) -> dict:
    cart = Basket(db, owner)
    changed = bool(cart.items)
    cart.reset()
    return cart.finish(validate=False, changed=changed)


TOOLS = {
    "search_restaurants": operation("Search open restaurants and eligible dishes in the profile city by default. "
        "Optionally scope by catalogue restaurant ID or explain why a named search had no eligible matches.",
        SearchInput, SearchResults, catalogue.tool_search),
    "get_menu": operation("Get the eligible menu for an original restaurant ID, with optional search filters.",
        c.MenuInput, Menu, lambda db, uid, a: catalogue.menu(db, uid, a.restaurant_id, a)),
    "add_to_cart": operation("Add a dish. Quantities accumulate to 99 per dish. Constraints persist until cleared.",
        Selection, c.CartView, lambda db, uid, a: Basket(db, uid).add(a)),
    "view_cart": operation("Read the caller's cart, current prices and budget in whole INR.",
        c.Empty, c.CartView, lambda db, uid, a: Basket(db, uid).summary()),
    "preview_order": operation("Validate the cart and obtain a short-lived confirmation to present for approval.",
        c.Empty, c.Preview, lambda db, uid, a: orders.preview(db, uid)),
    "place_order": operation("After approval, place the previewed simulated order. Obtain separate approval before returning an acknowledgement challenge.",
        c.Confirm, c.Placed | c.Acknowledgement, orders.place),
    "track_order": operation("Read the caller's order, purchased items and simulated status history.",
        c.OrderInput, c.Tracked, lambda db, uid, a: orders.track(db, uid, a.order_id)),
    "cancel_order": operation("Cancel the caller's order while PLACED or ACCEPTED.",
        c.OrderInput, c.Tracked, lambda db, uid, a: orders.track(db, uid, a.order_id, cancel=True)),
    "set_cart_quantity": operation("Set an existing line's absolute quantity (1–99).",
        c.ChangeQuantity, c.CartView, lambda db, uid, a: Basket(db, uid).update(a.dish_id, a.quantity)),
    "remove_from_cart": operation("Remove a cart line by original dish ID.", c.DishInput, c.CartView, remove),
    "replace_cart_item": operation("Atomically replace old_dish_id with dish_id and the requested quantity.",
        c.Replace, c.CartView, lambda db, uid, a: Basket(db, uid).add(a, replace=a.old_dish_id)),
    "clear_cart": operation("Clear all lines and staged constraints from the caller's cart.", c.Empty, c.CartView, clear),
    "list_orders": operation("List the caller's simulated orders, newest first.", c.Empty, c.RecentOrders,
        lambda db, uid, a: {"orders": orders.orders(db, uid)}),
}


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [types.Tool(name=name, description=op.description, inputSchema=op.inputs.model_json_schema(),
                       outputSchema=op.outputs.json_schema() | {"type": "object"}) for name, op in TOOLS.items()]


def result(payload: dict, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(isError=error, structuredContent=payload,
                                content=[types.TextContent(type="text", text=json.dumps(payload))])


def execute(owner: UUID, name: str, arguments: dict) -> types.CallToolResult:
    op = TOOLS.get(name)
    if op is None:
        return result({"code": "UNKNOWN_TOOL"}, True)
    try:
        args = op.inputs.model_validate(arguments)
    except ValidationError:
        code = "CONFIRMATION_REQUIRED" if name == "place_order" and not arguments.get("confirmation_id") else "INVALID_ARGUMENT"
        return result({"code": code}, True)
    try:
        with Session(engine()) as db:
            value = op.outputs.validate_python(op.execute(db, owner, args))
            return result(op.outputs.dump_python(value, mode="json"))
    except CommerceError as exc:
        return result({"code": exc.code}, True)
    except catalogue.UnknownRestaurant:
        return result({"code": "RESTAURANT_NOT_FOUND"}, True)
    except Exception:
        # SDK exception messages are model-visible. Never include inputs, SQL or credentials.
        return result({"code": "INTERNAL_ERROR"}, True)


@server.call_tool(validate_input=False)
async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
    owner = server.request_context.request.scope["twiggy_owner"]
    return await anyio.to_thread.run_sync(execute, owner, name, arguments)
