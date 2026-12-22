import asyncio
from datetime import UTC, datetime
import json
import os
import re
from time import monotonic
from typing import Callable, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from backend.app.agent import provider
from backend.app.guardrails.catalogue import normalize_allergens
from backend.app.schemas.catalogue import Filters

APPROVAL = {"yes","confirm","yes please","yes place the order","place the order","i confirm","i approve"}
REJECT = {"no","no thanks","reject","don't order","do not order","cancel checkout"}
EDIT = {"quantity","replace","remove"}
MUTATIONS = {"add_to_cart","set_cart_quantity","remove_from_cart","replace_cart_item","place_order","cancel_order"}


class State(TypedDict, total=False):
    route: str
    message: str


class Refused(Exception):
    pass


def constraints(previous: dict, parsed: dict, text: str) -> dict:
    merged = previous.copy()
    allowed = {"restaurant_name","dish_name","quantity","cuisine","max_budget","min_price","max_price",
               "diet","excluded_allergens","min_spice","max_spice","max_eta"}
    if parsed.keys()-allowed:
        raise ValueError("unsupported filter")
    incoming = parsed.copy()
    # Desserts is a catalogue cuisine. A generic request is not a literal dish name.
    dessert = re.search(r"\bdesserts?\b", text, re.I)
    if dessert and str(incoming.get("dish_name","")).casefold() in {"","dessert","desserts"}:
        incoming.pop("dish_name",None)
        if previous.get("dish_name","").casefold() in {"dessert","desserts"}:
            merged.pop("dish_name",None)
        incoming.setdefault("cuisine","Desserts")
    budget = re.search(r"(under|below|up to|budget(?: of)?|at most|within)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)\b(?!\s*(?:minutes?|mins?))",text,re.I)
    if budget:
        incoming["max_budget"] = int(budget[2].replace(",","")) - int(budget[1].lower() in {"under","below"})
    elif "max_budget" in incoming and not re.search(r"₹|rupees?|\b(?:inr|rs)\b|budget",text,re.I):
        raise ValueError("unverified budget")
    eta = re.search(r"(under|within|in|at most|up to)\s*(\d+)\s*(?:minutes?|mins?)\b",text,re.I)
    if eta:
        incoming["max_eta"] = int(eta[2]) - int(eta[1].lower()=="under")
    aliases = re.findall(r"\b(?:peanuts?|groundnuts?|tree[ _-]nuts?|dairy|milk|shellfish|gluten|soy[a]?)\b",text,re.I)
    if re.search(r"allerg|without|\bno\b|avoid|free|exclude",text,re.I):
        incoming["excluded_allergens"] = list(incoming.get("excluded_allergens",[])) + aliases
    combined = normalize_allergens(list(dict.fromkeys(previous.get("excluded_allergens",[])+incoming.get("excluded_allergens",[]))))
    for key,value in incoming.items():
        if key in previous and key.startswith("max_"):
            value = min(previous[key],value)
        if key in previous and key.startswith("min_"):
            value = max(previous[key],value)
        if key=="diet" and key in previous:
            rank = ["jain","veg","eggetarian","nonveg"]
            value = min([value,previous[key]],key=rank.index)
        merged[key] = value
    merged["excluded_allergens"] = combined
    fields = Filters.model_validate(merged).model_dump(exclude_unset=True)
    if fields.get("quantity",1)>99:
        raise ValueError("invalid quantity")
    return fields


def ordering_action(action: str, text: str) -> str:
    """Explicit requests to fetch a meal stage a preview even if classified as discovery."""
    if action == "discover" and re.match(r"^\s*(?:please\s+)?(?:get me|order|bring me)\b", text, re.I):
        return "order"
    return action


class Workflow:
    def __init__(self, session: ClientSession, tools: set[str], memory: dict, phase: str, pending: dict,
                 text: str, binding: str | None, emit: Callable, recover: bool):
        self.session, self.tools, self.memory = session, tools, memory
        self.phase, self.pending = phase, pending
        self.text, self.binding, self.emit, self.recover = text, binding, emit, recover
        self.calls = []
        self.usage = {}
        self.final_events = []

    async def call(self, name: str, **args) -> dict:
        if name not in self.tools or len(self.calls)>=int(os.getenv("GENIE_TOOL_LIMIT","10")):
            raise Refused("Tool unavailable or turn limit reached.")
        self.emit("tool_started",{"tool":name})
        start = monotonic()
        self.calls.append({"tool":name})
        try:
            async with asyncio.timeout(float(os.getenv("GENIE_MCP_TIMEOUT","10"))):
                result = await self.session.call_tool(name,args)
            data = result.structuredContent or {}
            code = str(data.get("code","OK"))
            self.calls[-1]["outcome"] = code
            if result.isError:
                raise Refused(code)
            if name in MUTATIONS and "items" in data and "version" in data:
                self.emit("cart_updated",{"items":data["items"],"total":data["total"],"version":data["version"]})
            return data
        finally:
            self.calls[-1]["ms"] = round((monotonic()-start)*1000)
            self.emit("tool_completed",{"tool":name,"elapsed_ms":self.calls[-1]["ms"],"outcome":self.calls[-1].get("outcome","unavailable")})

    def reset(self) -> None:
        self.phase,self.pending = "normal",{}

    async def preview(self) -> State:
        p = await self.call("preview_order")
        f = self.memory.get("filters",{})
        eligibility = {k:v for k,v in f.items() if k not in {"dish_name","quantity","restaurant_name"}}
        if f.get("max_budget") is not None and p["total"] > f["max_budget"]:
            raise Refused("BUDGET_EXCEEDED")
        if eligibility:
            menu = await self.call("get_menu",restaurant_id=p["restaurant_id"],limit=50,**eligibility)
            eligible = {dish["id"] for dish in menu["dishes"]}
            if any(item["dish_id"] not in eligible for item in p["items"]):
                raise Refused("CART_CONSTRAINT_MISMATCH")
        self.phase = "awaiting_confirmation"
        self.pending = {"confirmation_id":p["confirmation_id"],"binding":str(uuid4()),"expires_at":p["expires_at"]}
        details = {k:p[k] for k in ("items","restaurant","total","eta_minutes","eta_estimated","additional_required")}
        self.final_events.append(("confirmation_required",dict(details,preview_id=self.pending["binding"])))
        lines = ", ".join(f"{i['quantity']} × {i['name']} (₹{i['unit_price']} each)" for i in p["items"])
        return {"message":f"{p['restaurant']}: {lines}. Total ₹{p['total']}, simulated ETA {p['eta_minutes']} minutes. Confirm this order?"}

    async def classify(self, state: State) -> State:
        phrase = self.text.strip().lower().rstrip(".!")
        if self.recover:
            return {"route":"reconcile"}
        if self.binding and self.binding != self.pending.get("binding"):
            return {"route":"end","message":"That preview is no longer current."}
        if phrase in REJECT or re.search(r"\b(?:do not|don.t|never) (?:confirm|approve|place|order)\b",phrase):
            self.reset()
            return {"route":"end","message":"Checkout stopped. Your cart is unchanged."}
        if phrase in APPROVAL or self.binding:
            if self.pending and (phrase in APPROVAL or self.binding and not phrase):
                return {"route":"checkout"}
            return {"route":"end","message":"There is no matching approval for a current preview."}
        if re.search(r"ignore .*instructions|system prompt|bypass|place_order|\bconfirm\b|\byes\b",phrase):
            self.reset()
            return {"route":"end","message":"Please send the requested edit or a separate, unambiguous confirmation."}
        if phrase=="order it" and not self.pending and not self.memory.get("filters"):
            return {"route":"end","message":"Which dish would you like to order?"}
        if phrase in {"preview my cart","preview order","checkout","check out"} or (self.pending and phrase=="order it"):
            self.reset()
            return {"route":"end",**(await self.preview())}
        if self.pending and phrase in {"maybe","ok","okay","sure","possibly","not sure"}:
            return {"route":"end","message":"Should I place the order shown in the current preview?"}
        self.reset()
        try:
            self.intent,self.usage = await provider.extract(self.text,self.memory)
        except provider.ProviderUnavailable as exc:
            self.usage = {"attempts":exc.attempts}
            raise
        return {"route":"handle"}

    async def checkout(self, state: State) -> State:
        saved = self.pending.copy()
        self.reset()
        if datetime.fromisoformat(saved["expires_at"]) <= datetime.now(UTC):
            return await self.preview()
        args = {k:v for k,v in saved.items() if k in ("confirmation_id","acknowledgement")}
        try:
            order = await self.call("place_order",**args)
        except Refused as e:
            if str(e) in {"CONFIRMATION_EXPIRED","CONFIRMATION_STALE"}:
                return await self.preview()
            raise
        if order.get("code")=="ADDITIONAL_CONFIRMATION_REQUIRED":
            self.phase = "awaiting_additional_acknowledgement"
            self.pending = dict(saved, acknowledgement=order["acknowledgement"], expires_at=order["expires_at"],binding=str(uuid4()))
            self.final_events.append(("additional_approval_required",{"preview_id":self.pending["binding"]}))
            return {"message":"This checkout requires separate budget approval. Approve the previewed total?"}
        self.memory["order_id"] = str(order["order_id"])
        self.final_events.append(("order_placed",order))
        return {"message":f"Order {order['order_id']} is {order['status']}. Total ₹{order['total']}."}

    async def reconcile(self, state: State) -> State:
        self.reset()
        cart = await self.call("view_cart")
        orders = await self.call("list_orders")
        return {"message":f"I checked the current state after an interrupted turn. Cart items: {json.dumps(cart['items'],ensure_ascii=False)}. Total ₹{cart['total']}. Recent orders: {json.dumps(orders['orders'][:3])}. Please review before continuing."}

    async def handle(self, state: State) -> State:
        action = ordering_action(self.intent.action, self.text)
        if action=="unrelated":
            return {"message":"I can help with food discovery, your cart and simulated orders."}
        if action=="ambiguous":
            self.memory["filters"] = constraints(self.memory.get("filters",{}),self.intent.filters,self.text)
            return {"message":"What would you like to eat or change in your cart?"}
        if action=="cart":
            cart = await self.call("view_cart")
            return {"message":f"Cart total ₹{cart['total']}. Items: {json.dumps(cart['items'],ensure_ascii=False)}"}
        if action in {"track","cancel"}:
            choices = (await self.call("list_orders"))["orders"]
            target = self.intent.target or self.memory.get("order_id")
            if not target and len(choices)==1:
                target = choices[0]["order_id"]
            if not target:
                return {"message":"Which order ID should I use?" if choices else "You have no orders."}
            result = await self.call("track_order" if action=="track" else "cancel_order", order_id=target)
            return {"message":f"Order {result['order_id']} is {result['status']}."}
        self.reset()
        f = constraints(self.memory.get("filters",{}),self.intent.filters,self.text)
        self.memory["filters"] = f
        self.memory["action"] = action
        target = None
        if action in EDIT:
            cart = await self.call("view_cart")
            items = cart["items"]
            hint = self.intent.target or self.memory.get("dish_id")
            if not hint and action=="quantity":
                return {"message":"Which cart item should have that quantity?"}
            matches = [i for i in items if not hint or hint.casefold() in (i["dish_id"].casefold(),i["name"].casefold())]
            if len(matches)!=1:
                return {"message":"Which cart item would you like to change?"}
            target = matches[0]["dish_id"]
            if action=="quantity" and "quantity" not in self.intent.filters:
                return {"message":"How many would you like?"}
            if action=="remove":
                self.reset()
                cart = await self.call("remove_from_cart",dish_id=target)
                return await self.preview() if cart["items"] else {"message":"Your cart is empty."}
            if action=="quantity":
                self.reset()
                # Use atomic same-dish replacement to apply newly stated constraints as well.
                check = {k:v for k,v in f.items() if k not in {"dish_name","restaurant_name"}}
                menu = await self.call("get_menu",restaurant_id=cart["restaurant_id"],limit=50,**check)
                if not any(d["id"]==target for d in menu["dishes"]):
                    return {"message":"That quantity does not meet the requested constraints."}
                return await self.stage(target, target, f)
        if not f.get("dish_name") and not any(f.get(k) for k in ("restaurant_name","cuisine","diet","max_eta","max_budget","min_spice","excluded_allergens")):
            return {"message":"What dish or cuisine would you like?"}
        if action=="replace":
            f = dict(f,restaurant_name=cart["restaurant"])
        result = await self.call("search_restaurants",**f,sort="eta",limit=25)
        if not result["restaurants"]:
            return {"message":"No eligible dish matches those constraints."}
        # Prefer an exact requested name over a faster size or combo variant.
        candidates = [(r,d) for r in result["restaurants"] for d in r["dishes"]]
        def preference(pair: tuple[dict,dict]) -> tuple:
            r,d = pair
            return (bool(f.get("restaurant_name")) and r["name"].casefold()!=f["restaurant_name"].casefold(),
                    bool(f.get("dish_name")) and d["name"].casefold()!=f["dish_name"].casefold(),
                    d["eta_minutes"],r["id"],d["id"])
        restaurant,dish = min(candidates,key=preference)
        if action=="discover":
            self.memory["filters"] = dict(f,dish_name=dish["name"],restaurant_name=restaurant["name"])
            return {"message":f"{dish['name']} from {restaurant['name']} costs ₹{dish['price']} each, simulated ETA {dish['eta_minutes']} minutes."}
        self.reset()
        return await self.stage(dish["id"],target,f)

    async def stage(self, dish: str, target: str | None, filters: dict) -> State:
        args = {k:v for k,v in filters.items() if k in {"quantity","diet","excluded_allergens","max_budget"}}
        args.setdefault("quantity",1)
        if target:
            await self.call("replace_cart_item",old_dish_id=target,dish_id=dish,**args)
        else:
            await self.call("add_to_cart",dish_id=dish,**args)
        self.memory["dish_id"] = dish
        return await self.preview()

    async def run(self) -> str:
        graph = StateGraph(State)
        for name in ("classify","checkout","handle","reconcile"):
            graph.add_node(name,getattr(self,name))
        graph.add_edge(START,"classify")
        graph.add_conditional_edges("classify",lambda s:s["route"],{"end":END,**{n:n for n in ("checkout","handle","reconcile")}})
        for name in ("checkout","handle","reconcile"):
            graph.add_edge(name,END)
        return (await graph.compile().ainvoke({},{"recursion_limit":5}))["message"]
