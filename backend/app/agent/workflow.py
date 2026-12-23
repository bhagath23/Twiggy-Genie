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
from backend.app.agent.commands import COUNTS, MULTIPLE_EDITS, SAME_RESTAURANT, command_text, named_intent
from backend.app.guardrails.catalogue import normalize_allergens
from backend.app.schemas.catalogue import Filters
from backend.app.services.catalogue_terms import canonical_dish_name, dessert_category

APPROVAL = {"yes","confirm","yes please","yes place the order","place the order","i confirm","i approve"}
REJECT = {"no","no thanks","reject","don't order","do not order","cancel checkout"}
EDIT = {"quantity","replace","remove"}
MUTATIONS = {"add_to_cart","set_cart_quantity","remove_from_cart","replace_cart_item","clear_cart","place_order","cancel_order"}
REFERENCE = re.compile(
    r"(?:please )?(?:order|add|get|bring) (?:it|that|this|that one|this one)(?: to (?:my |the )?cart)?")
COUNT_EDIT = re.compile(r"(?:please )?(?:make (?:it|that)|set (?:the )?quantity to|change (?:it|that) to) ([-+]?\d+(?:\.\d+)?|[a-z]+)")
SELECTORS = {"dish_name","restaurant_name","cuisine","quantity","sort"}
GENERIC_DISH = {"food","meal","meals","something","anything","lunch","dinner","breakfast","snack"}
OTHER = re.compile(r"\b(?:else|another|different)\b", re.I)
CHEAPER = re.compile(r"\b(?:cheaper|less expensive|lower[ -]priced)\b", re.I)
MILDER = re.compile(r"\b(?:milder|less spicy)\b", re.I)
CLEAR_CART = re.compile(r"(?:please )?(?:cancel|clear|empty) (?:my |the )?(?:cart|basket)")
FOOD_AND_DRINK = re.compile(
    r"\b(?:want|find|suggest|order|add|get me|bring me)\b.+?\s(?:and|plus)\s+"
    r"(?:(?:a|some|something to)\s+)?(?:drinks?|beverages?|juice|lassi|soda|tea|coffee)\b", re.I)


class State(TypedDict, total=False):
    route: str
    message: str


class Refused(Exception):
    pass


def check_quantity(value: object) -> int:
    if type(value) not in (int,float) or not 1 <= value <= 99 or value != int(value):
        raise Refused("INVALID_QUANTITY")
    return int(value)


def constraints(previous: dict, parsed: dict, text: str) -> dict:
    merged = previous.copy()
    allowed = {"restaurant_name","dish_name","quantity","cuisine","max_budget","min_price","max_price",
               "diet","excluded_allergens","min_spice","max_spice","max_eta","sort"}
    if parsed.keys()-allowed:
        raise ValueError("unsupported filter")
    incoming = parsed.copy()
    name = str(incoming.get("dish_name","")).casefold().strip()
    if name in GENERIC_DISH:
        incoming.pop("dish_name",None)
        name = ""
    if dessert_category(name) or (not name and re.search(r"\b(?:desserts?|sweets)\b", text, re.I)):
        incoming.pop("dish_name",None)
        if dessert_category(previous.get("dish_name")):
            merged.pop("dish_name",None)
        incoming.setdefault("cuisine","Desserts")
    if "quantity" in incoming:
        incoming["quantity"] = check_quantity(incoming["quantity"])
    if re.search(r"\b(?:cheapest|lowest[ -](?:priced|price)|least expensive)\b",text,re.I):
        incoming["sort"] = "price"
    elif re.search(r"\b(?:fastest|quickest|soonest)\b",text,re.I):
        incoming["sort"] = "eta"
    elif re.search(r"\b(?:top|highest|best)[ -]rated\b",text,re.I):
        incoming["sort"] = "rating"
    budget = re.search(r"\b(under|below|up to|budget(?: of)?|at most|within)\s*(?:₹|rs\.?|inr)?\s*(\d[\d,]*)\b(?![\d,.]|\s*(?:minutes?|mins?|hours?)\b)",text,re.I)
    if budget:
        incoming["max_budget"] = int(budget[2].replace(",","")) - int(budget[1].lower() in {"under","below"})
    elif "max_budget" in incoming and not re.search(r"₹|rupees?|\b(?:inr|rs)\b|budget",text,re.I):
        # A number with no money framing cannot raise the saved budget.
        incoming.pop("max_budget")
    eta = re.search(r"\b(under|within|in|at most|up to)\s*(\d+)\s*(minutes?|mins?|hours?)\b",text,re.I)
    if eta:
        incoming["max_eta"] = int(eta[2]) * (60 if eta[3].lower().startswith("hour") else 1) - int(eta[1].lower()=="under")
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
    if "quantity" in fields:
        check_quantity(fields["quantity"])
    return fields


def ordering_action(action: str, text: str, named_servings: bool = False) -> str:
    """Explicit requests to fetch a meal stage a preview even if classified as discovery."""
    if action == "discover" and re.match(r"^\s*(?:please\s+)?(?:get me|order|bring me|add|find and add)\b", text, re.I):
        return "order"
    if (action == "discover" and named_servings and "?" not in text
            and re.search(r"\bfor (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b", text, re.I)
            and not re.search(r"\b(?:find|show|search|suggest|recommend|compare|cheapest|fastest|which|price|how much)\b", text, re.I)):
        return "order"
    return action


def blocked_message(requested: str, blocked: dict) -> str:
    reasons = []
    if blocked["allergens"]:
        labels = ", ".join(a.replace("_"," ") for a in blocked["allergens"])
        reasons.append(f"listed allergens ({labels})")
    if blocked["diets"]:
        diets = {"veg":"vegetarian","jain":"Jain","eggetarian":"eggetarian","nonveg":"nonvegetarian"}
        labels = ", ".join(diets[d] for d in blocked["diets"])
        reasons.append(f"the {labels} diet requirement")
    if blocked["closed"]:
        reasons.append("restaurant closed")
    return f"No eligible match for {requested}. Catalogue matches were ruled out by " + ", ".join(reasons) + "."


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
        eligibility = {k:v for k,v in f.items() if k not in SELECTORS}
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
        return {"message":f"Ready to review from {p['restaurant']}: {lines}. Total ₹{p['total']}, about {p['eta_minutes']} minutes. Shall I place the order?"}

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
        if phrase in {"preview my cart","preview order","place my order","checkout","check out"}:
            self.reset()
            return {"route":"end",**(await self.preview())}
        if self.pending and phrase in {"maybe","ok","okay","sure","possibly","not sure"}:
            return {"route":"end","message":"Should I place the order shown in the current preview?"}
        self.reset()
        self.text = command_text(self.text)
        phrase = self.text.lower().rstrip(".!")
        if MULTIPLE_EDITS.search(phrase):
            return {"route":"end","message":"Which change should I make first? I haven’t changed your cart."}
        if CLEAR_CART.fullmatch(phrase):
            await self.call("clear_cart")
            self.memory.pop("offer",None)
            self.memory.pop("dish_id",None)
            return {"route":"end","message":"Your cart is empty."}
        if FOOD_AND_DRINK.search(phrase):
            return {"route":"end","message":"You’re looking for food and a drink. Which should I find first?"}
        if REFERENCE.fullmatch(phrase):
            self.edit_quantity = None
            return {"route":"reference"}
        if count := COUNT_EDIT.fullmatch(phrase):
            value = COUNTS.get(count[1])
            if value is not None or not count[1].isalpha():
                self.edit_quantity = check_quantity(value if value is not None else float(count[1]))
                return {"route":"reference"}
        if re.fullmatch(r"(?:i(?:['’]m| am) )?(?:really |very )?hungry", phrase):
            return {"route":"end","message":"What sounds good right now: a particular dish, a quick meal, or something within a budget?"}
        if re.fullmatch(r"(?:where is|track|what is the status of) my (?:latest |last )?order\??", phrase):
            self.intent = provider.Intent(action="track")
            return {"route":"handle"}
        intent = named_intent(self.text)
        if intent is not None:
            self.intent = intent
            return {"route":"handle"}
        if ((SAME_RESTAURANT.search(phrase) and OTHER.search(phrase)) or
                re.fullmatch(r"(?:(?:show|find|suggest)(?: me)? )?(?:something |anything )?"
                             r"(?:cheaper|milder|less expensive|less spicy)\??", phrase)):
            self.intent = provider.Intent(action="discover")
            return {"route":"handle"}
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
        self.memory.pop("offer",None)
        self.memory.pop("dish_id",None)
        self.final_events.append(("order_placed",order))
        return {"message":f"Order {order['order_id']} is {order['status']}. Total ₹{order['total']}."}

    async def reconcile(self, state: State) -> State:
        self.reset()
        cart = await self.call("view_cart")
        orders = await self.call("list_orders")
        return {"message":f"I checked the current state after an interrupted turn. Cart items: {json.dumps(cart['items'],ensure_ascii=False)}. Total ₹{cart['total']}. Recent orders: {json.dumps(orders['orders'][:3])}. Please review before continuing."}

    async def eligible_dish(self, restaurant_id: str, dish_id: str, filters: dict) -> bool:
        checks = {k:v for k,v in filters.items() if k not in {"dish_name","restaurant_name","sort"}}
        menu = await self.call("get_menu",restaurant_id=restaurant_id,limit=50,**checks)
        return any(dish["id"] == dish_id for dish in menu["dishes"])

    async def reference(self, state: State) -> State:
        cart = await self.call("view_cart")
        offer = self.memory.get("offer")
        filters = dict(self.memory.get("filters",{}))
        if self.edit_quantity is not None:
            filters["quantity"] = self.edit_quantity
        if cart["items"] and self.edit_quantity is None and re.match(r"(?:please )?order\b", self.text,re.I):
            return await self.preview()
        if offer and (not cart["items"] or self.edit_quantity is None) and not any(
                item["dish_id"]==offer["dish_id"] for item in cart["items"]):
            if cart["items"] and offer["restaurant_id"] != cart["restaurant_id"]:
                return {"message":"That dish is from a different restaurant. Your cart is unchanged."}
            offered_filters = constraints(filters,offer.get("relative_limits",{}),"")
            if not await self.eligible_dish(offer["restaurant_id"],offer["dish_id"],offered_filters):
                return {"message":"That suggestion no longer fits your saved preferences or requested quantity. Would you like another option?"}
            self.memory["filters"] = filters
            return await self.stage(offer["dish_id"],None,filters)
        if not cart["items"]:
            return {"message":"Which dish would you like me to find for you?"}
        if self.edit_quantity is None:
            return await self.preview()
        hint = self.memory.get("dish_id")
        items = [item for item in cart["items"] if item["dish_id"]==hint] or cart["items"]
        if len(items)!=1:
            return {"message":"Which item in your cart should I change to that quantity?"}
        target = items[0]["dish_id"]
        if not await self.eligible_dish(cart["restaurant_id"],target,filters):
            return {"message":"That quantity does not fit the current budget or other constraints. Would you like a smaller quantity?"}
        self.memory["filters"] = filters
        return await self.stage(target,target,filters)

    async def handle(self, state: State) -> State:
        named_servings = bool(self.intent.filters.get("dish_name") and self.intent.filters.get("quantity"))
        action = ordering_action(self.intent.action, self.text, named_servings)
        if action=="unrelated":
            return {"message":"I can help with food discovery, your cart and simulated orders."}
        if action=="cart":
            cart = await self.call("view_cart")
            if not cart["items"]:
                return {"message":"Your cart is empty. Tell me a dish, budget or delivery time and I'll look for options."}
            lines = ", ".join(f"{i['quantity']} × {i['name']}" for i in cart["items"])
            return {"message":f"Your cart has {lines}, totaling ₹{cart['total']}."}
        if action in {"track","cancel"}:
            choices = (await self.call("list_orders"))["orders"]
            target = self.intent.target or self.memory.get("order_id")
            if not target and len(choices)==1:
                target = choices[0]["order_id"]
            if not target:
                return {"message":"Which order ID should I use?" if choices else "You have no orders."}
            result = await self.call("track_order" if action=="track" else "cancel_order", order_id=target)
            message = f"Order {result['order_id']} is {result['status']}."
            if action == "track" and len(result["history"]) > 1:
                states = " → ".join(event["status"] for event in result["history"])
                message += f" Simulated progress: {states}."
            return {"message":message}
        self.reset()
        offer = self.memory.get("offer") or {}
        same = bool(SAME_RESTAURANT.search(self.text))
        other = same and bool(OTHER.search(self.text))
        cheaper, milder = bool(CHEAPER.search(self.text)), bool(MILDER.search(self.text))
        if action in {"discover","order","ambiguous"} and not (same or cheaper or milder):
            self.memory.pop("offer",None)
        previous = self.memory.get("filters",{})
        if action in {"discover","order","ambiguous"}:
            # Keep safety constraints but make each new search free to select
            # a different dish, restaurant, or ranking from the prior turn.
            previous = {k:v for k,v in previous.items() if k not in SELECTORS}
        f = constraints(previous,self.intent.filters,self.text)
        if action=="ambiguous":
            fresh = constraints({},self.intent.filters,self.text)
            if not self.searchable(fresh) and not (same or cheaper or milder):
                return {"message":"What sounds good right now: a particular dish, a quick meal, or something within a budget?"}
            action = ordering_action("discover",self.text,named_servings)
        self.memory["filters"] = f
        self.memory["action"] = action
        target = None
        if action in EDIT:
            cart = await self.call("view_cart")
            items = cart["items"]
            hint = self.intent.target or self.memory.get("dish_id")
            if not hint and action=="quantity":
                return {"message":"Which cart item should have that quantity?"}
            matches = [i for i in items if not hint or hint.casefold()==i["dish_id"].casefold()
                       or canonical_dish_name(hint) in canonical_dish_name(i["name"])]
            if len(matches)>1 and hint:
                exact = [i for i in matches if canonical_dish_name(hint)==canonical_dish_name(i["name"])]
                matches = exact or matches
            if len(matches)!=1:
                return {"message":"Which cart item would you like to change?"}
            target = matches[0]["dish_id"]
            if action=="quantity" and "quantity" not in self.intent.filters:
                return {"message":"How many would you like?"}
            if action=="remove":
                count = f.get("quantity") if "quantity" in self.intent.filters else None
                if count is not None and count > matches[0]["quantity"]:
                    return {"message":f"There are only {matches[0]['quantity']} of that item in your cart."}
                left = matches[0]["quantity"] - count if count is not None else 0
                cart = await self.call("set_cart_quantity",dish_id=target,quantity=left) if left else (
                    await self.call("remove_from_cart",dish_id=target))
                self.memory.pop("offer",None)
                self.memory.pop("dish_id",None)
                return await self.preview() if cart["items"] else {"message":"Your cart is empty."}
            if action=="quantity":
                self.reset()
                # Use atomic same-dish replacement to apply newly stated constraints as well.
                if not await self.eligible_dish(cart["restaurant_id"],target,f):
                    return {"message":"That quantity does not meet the requested constraints."}
                return await self.stage(target, target, f)
        if action=="replace" and not any(k in self.intent.filters for k in {"dish_name","cuisine"}):
            return {"message":"What dish would you like to replace it with?"}
        if not self.searchable(f) and not (same or cheaper or milder):
            return {"message":"What would you like to eat, or should I look for something quick or within a budget?"}
        query = f.copy()
        if cheaper or milder:
            if (cheaper and "unit_price" not in offer) or (milder and "spice_level" not in offer):
                return {"message":"Which dish should I compare against?"}
            if cheaper:
                if offer["unit_price"] == 0:
                    return {"message":"That suggestion is already at the lowest possible price."}
                query["max_price"] = min(query.get("max_price",offer["unit_price"]), offer["unit_price"]-1)
                query.setdefault("sort","price")
            if milder:
                if offer["spice_level"] == 0:
                    return {"message":"That suggestion is already listed as non-spicy."}
                query["max_spice"] = min(query.get("max_spice",5),offer["spice_level"]-1)
            if query.get("min_price",0) > query.get("max_price",float("inf")) or query.get("min_spice",0) > query.get("max_spice",5):
                return {"message":"There is no room for that change within your current limits."}
        if action=="replace":
            query.pop("restaurant_name",None)
            if "cuisine" not in self.intent.filters:
                query.pop("cuisine",None)
            menu = await self.call("get_menu",restaurant_id=cart["restaurant_id"],**dict(query,limit=50))
            restaurants = [menu]
        else:
            excluded_names = set()
            if same or (action == "order" and not query.get("restaurant_name")):
                cart = await self.call("view_cart")
                venue = cart["restaurant_id"] or (offer.get("restaurant_id") if same else None)
                if same and not venue:
                    return {"message":"Which restaurant should I use?"}
                if venue:
                    query["restaurant_id"] = venue
                    query.pop("restaurant_name",None)
                if other:
                    excluded_names = {canonical_dish_name(i["name"]) for i in cart["items"]}
                    if offer.get("restaurant_id") == venue and offer.get("name"):
                        excluded_names.add(canonical_dish_name(offer["name"]))
            result = await self.call("search_restaurants",**dict(query,sort=query.get("sort","eta"),limit=50,
                                                                explain_no_match=True))
            restaurants = result["restaurants"]
        # Prefer an exact requested name over a faster size or combo variant.
        candidates = [(r,d) for r in restaurants for d in r["dishes"]]
        if other and action != "replace":
            candidates = [(r,d) for r,d in candidates if canonical_dish_name(d["name"]) not in excluded_names]
        if not candidates:
            requested = f.get("dish_name") or f.get("cuisine") or "food"
            if action != "replace" and (blocked := result.get("blocked_by")):
                return {"message": blocked_message(requested, blocked)}
            return {"message":f"No eligible dish matches your search for {requested} with the current city, diet, allergens and limits."}

        def preference(pair: tuple[dict,dict]) -> tuple:
            r,d = pair
            rank = {"price":d["price"], "eta":d["eta_minutes"], "rating":-d["rating"]}
            return (rank.get(query.get("sort"),0),
                    bool(f.get("restaurant_name")) and r["name"].casefold()!=f["restaurant_name"].casefold(),
                    bool(f.get("dish_name")) and canonical_dish_name(d["name"])!=canonical_dish_name(f["dish_name"]),
                    d["eta_minutes"],r["id"],d["id"])
        restaurant,dish = min(candidates,key=preference)
        if action=="discover":
            selected = {"dish_id":dish["id"],"restaurant_id":restaurant["id"],"name":dish["name"],
                        "unit_price":dish["price"],"spice_level":dish["spice_level"]}
            relative_limits = {k:query[k] for k,active in (("max_price",cheaper),("max_spice",milder)) if active}
            self.memory["offer"] = dict(selected,relative_limits=relative_limits)
            quantity = f.get("quantity",1)
            self.final_events.append(("recommendation",dict(selected,quantity=quantity,
                                                            eta_minutes=dish["eta_minutes"])))
            intro = {"price":"The lowest-priced match is", "rating":"A top-rated match is",
                     "eta":"The quickest match is"}.get(query.get("sort"),"I found")
            price = f"₹{dish['price']}" if quantity==1 else f"₹{dish['total_price']} for {quantity}"
            return {"message":f"{intro} {dish['name']} from {restaurant['name']} at {price}, about {dish['eta_minutes']} minutes away. Say “add that” to review it in your cart."}
        self.reset()
        self.memory.pop("offer",None)
        return await self.stage(dish["id"],target,f)

    @staticmethod
    def searchable(filters: dict) -> bool:
        return any(filters.get(key) is not None and filters[key] != []
                   for key in ("dish_name","cuisine","restaurant_name","diet","max_eta","max_budget",
                               "min_price","max_price","min_spice","max_spice","excluded_allergens","sort"))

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
        for name in ("classify","checkout","handle","reconcile","reference"):
            graph.add_node(name,getattr(self,name))
        graph.add_edge(START,"classify")
        graph.add_conditional_edges("classify",lambda s:s["route"],{"end":END,**{n:n for n in ("checkout","handle","reconcile","reference")}})
        for name in ("checkout","handle","reconcile","reference"):
            graph.add_edge(name,END)
        return (await graph.compile().ainvoke({},{"recursion_limit":5}))["message"]
