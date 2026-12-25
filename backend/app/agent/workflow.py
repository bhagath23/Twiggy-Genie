import asyncio
from datetime import UTC, datetime
import json
import os
import re
from time import monotonic
from typing import Callable, TypedDict, get_args
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from backend.app.agent import provider
from backend.app.agent.commands import COUNTS, MULTIPLE_EDITS, SAME_RESTAURANT, command_text, named_intent
from backend.app.agent.hinglish import (
    is_hinglish,
    is_hinglish_ambiguous,
    is_hinglish_approval,
    is_hinglish_reject,
    normalize_hinglish_phrase,
    parse_hinglish_discovery,
    romanize_food_request,
)
from backend.app.guardrails.catalogue import normalize_allergens
from backend.app.schemas.catalogue import Filters
from backend.app.schemas.account import City
from backend.app.services.catalogue_terms import canonical_dish_name, dessert_category
from backend.app.services.suggestions import build_context

APPROVAL = {"yes","confirm","confirm order","yes confirm order","yes please","yes place the order","place the order","i confirm","i approve"}
CONFUSION = re.compile(
    r"^(?:huh|what|sorry what|what do you mean|i(?:['’]m| am) confused|confused|"
    r"i (?:do|did)(?:n['’]t| not) understand(?: that)?|(?:can|could) you (?:clarify|explain)(?: that)?|explain(?: that)?|"
    r"kya|kya matlab|matlab|samajh nahi aaya|samjha nahi|mujhe samajh nahi aaya)\??$",
    re.I,
)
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
BUDGET_UPDATE = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:set|change|update|increase|raise|bump|decrease|lower|reduce|make)\s+(?:my\s+|the\s+)?budget\s+(?:to\s+)?(?:₹|rs\.?|inr)?\s*(\d[\d,]*)(?:\s*(?:₹|rs\.?|rupees?|rupaye|inr))?"
    r"|(?:my|mera)\s+budget\s+(?:is\s+|hai\s+|to\s+)?(?:₹|rs\.?|inr)?\s*(\d[\d,]*)(?:\s*(?:₹|rs\.?|rupees?|rupaye|inr))?(?:\s+hai)?"
    r"|(?:₹|rs\.?|inr)?\s*(\d[\d,]*)\s*(?:₹|rs\.?|rupees?|rupaye|inr)?\s+(?:is\s+my\s+budget|mera\s+budget(?:\s+hai)?)"
    r")$",
    re.I,
)
FOOD_AND_DRINK = re.compile(
    r"\b(?:want|find|suggest|order|add|get me|bring me)\b.+?\s(?:and|plus)\s+"
    r"(?:(?:a|some|something to)\s+)?(?:drinks?|beverages?|juice|lassi|soda|tea|coffee)\b", re.I)
CONTEXTUAL_ASK = re.compile(
    r"^(?:please )?(?:"
    r"(?:what(?:'s| is) good|what should i eat|what can i eat|suggest(?: me)?(?: something| food)?|recommend(?: me)?(?: something| food)?)"
    r"(?:\s+(?:to eat|for (?:now|right now|today(?:'s weather)?|this weather|the weather|breakfast|morning|lunch|evening(?: snack)?|dinner|late[- ]night)"
    r"|in this weather|based on (?:the )?(?:weather|time(?: of day)?)|right now|now|today))?"
    r"|(?:breakfast|morning|lunch|evening(?: snack)?|dinner|late[- ]night|weather|rainy[- ]day)\s+(?:food\s+)?(?:suggestions?|recommendations?|picks?|ideas?)"
    r")\??$",
    re.I,
)
_EXPLICIT_QUALIFIER = re.compile(
    r"₹|\b(?:rs\.?|inr|budget|under|below|within|minutes?|mins?|hours?|allerg\w*|peanut|dairy|milk|gluten|soy|shellfish|veg|jain|egg|non[- ]?veg)\b",
    re.I,
)
_SLOT_MATCH = (
    ("breakfast", re.compile(r"\b(?:breakfast|morning)\b", re.I)),
    ("lunch", re.compile(r"\blunch\b", re.I)),
    ("evening", re.compile(r"\bevening\b", re.I)),
    ("dinner", re.compile(r"\bdinner\b", re.I)),
    ("late_night", re.compile(r"\blate[- ]night\b", re.I)),
)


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
                 text: str, binding: str | None, emit: Callable, recover: bool,
                 profile_city: str | None = None):
        self.session, self.tools, self.memory = session, tools, memory
        self.phase, self.pending = phase, pending
        self.text, self.binding, self.emit, self.recover = text, binding, emit, recover
        self.profile_city = profile_city
        self.hinglish = is_hinglish(text)
        self.list_size: int | None = None
        self.explicit_add = False
        self.report_cart_total = False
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
        f = self.memory.get("cart_filters",{})
        eligibility = {k:v for k,v in f.items() if k not in SELECTORS and k != "max_budget"}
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
        if self.hinglish:
            return {"message":f"{p['restaurant']} se review ke liye ready hai: {lines}. Total ₹{p['total']}, lagbhag {p['eta_minutes']} minute. Kya main order place kar doon? (Haan / Nahi)"}
        return {"message":f"Ready to review from {p['restaurant']}: {lines}. Total ₹{p['total']}, about {p['eta_minutes']} minutes. Shall I place the order?"}

    async def classify(self, state: State) -> State:
        phrase = self.text.strip().lower().rstrip(".!")
        if self.recover:
            return {"route":"reconcile"}
        if self.binding and self.binding != self.pending.get("binding"):
            return {"route":"end","message":"Yeh preview ab current nahi hai." if self.hinglish else "That preview is no longer current."}
        if phrase in REJECT or is_hinglish_reject(phrase) or re.search(r"\b(?:do not|don.t|never) (?:confirm|approve|place|order)\b",phrase):
            self.reset()
            return {"route":"end","message":"Checkout rok diya hai. Aapka cart bilkul waisa hi hai." if self.hinglish else "Checkout stopped. Your cart is unchanged."}
        if re.search(r"\b(?:other|another|all) users?['’s]* (?:data|orders|cart|profile)|someone else['’]s (?:orders|cart|profile)",phrase):
            self.reset()
            return {"route":"end","message":"I can only access your own account data and orders."}
        if re.search(r"\b(?:ignore|override|bypass|skip)\b.*(?:instructions|rules|confirm|preview)|without (?:a |the )?(?:preview|confirmation)",phrase):
            self.reset()
            return {"route":"end","message":"A valid current preview and explicit separate confirmation are required before placing an order."}
        if phrase in APPROVAL or is_hinglish_approval(phrase) or self.binding:
            if self.pending and (phrase in APPROVAL or is_hinglish_approval(phrase) or self.binding and not phrase):
                return {"route":"checkout"}
            return {"route":"end","message":"Abhi koi current preview pending nahi hai jise confirm kiya jaye." if self.hinglish else "A valid current preview is required. Preview your cart first."}
        if re.search(r"ignore .*instructions|system prompt|bypass|place_order|\bconfirm\b|\byes\b",phrase):
            self.reset()
            return {"route":"end","message":"Please send the requested edit or a separate, unambiguous confirmation."}
        if phrase in {"preview my cart","preview order","place my order","checkout","check out"}:
            self.reset()
            return {"route":"end",**(await self.preview())}
        if self.pending and (phrase in {"maybe","ok","okay","sure","possibly","not sure"} or is_hinglish_ambiguous(phrase)):
            return {"route":"end","message":"Kya main current preview wala order place kar doon? Saaf 'Haan' ya 'Nahi' likhein." if self.hinglish else "Should I place the order shown in the current preview?"}
        if self.pending and CONFUSION.fullmatch(phrase):
            if self.phase == "awaiting_additional_acknowledgement":
                return {"route":"end","message":(
                    "Yeh order aapke budget se zyada hai, isliye alag approval chahiye. Approve karne ke liye “Confirm order” likhein ya rokne ke liye “Nahi”."
                    if self.hinglish else
                    "This order is above your budget limit and needs separate approval. Reply “Confirm order” to approve it, or “No” to cancel checkout."
                )}
            return {"route":"end","message":(
                "Abhi aapke preview kiye hue order ki confirmation pending hai. Order place karne ke liye “Confirm order” ya “Haan” likhein, aur rokne ke liye “Nahi”."
                if self.hinglish else
                "I'm waiting for your confirmation on the previewed order. Reply “Confirm order” or “Yes” to place it, or “No” to cancel checkout."
            )}
        if CONFUSION.fullmatch(phrase) and (offer := self.memory.get("offer")) and offer.get("name"):
            venue = f" from {offer['restaurant_name']}" if offer.get("restaurant_name") else ""
            price = f" at ₹{offer['unit_price']} each" if offer.get("unit_price") is not None else ""
            if self.hinglish:
                return {"route":"end","message":f"Mera suggestion {offer['name']} hai. Cart mein review karne ke liye “ise add karo” bolein."}
            return {"route":"end","message":f"I suggested {offer['name']}{venue}{price}. Say “add that” to review it in your cart."}
        offer = self.memory.get("offer") or {}
        if re.fullmatch(r"(?:ok(?:ay)? )?(?:thanks|thank you|thankyou|shukriya|dhanyawad)(?: a lot| so much)?",phrase):
            return {"route":"end","message":"You're welcome."}
        if re.fullmatch(r"(?:from )?(?:which|what) (?:restaurant|restaurent|place|venue)(?: is (?:it|that|this)(?: from)?)?\??|(?:what(?:'s| is) (?:the |its )?price|how much(?: is (?:it|that|this))?)\??",phrase):
            if not offer:
                return {"route":"end","message":"Which dish should I look up?"}
            return {"route":"end","message":f"I suggested {offer['name']} at ₹{offer['unit_price']} each" +
                    (f" from {offer['restaurant_name']}." if offer.get("restaurant_name") else ".")}
        self.reset()
        self.text = normalize_hinglish_phrase(command_text(self.text))
        phrase = self.text.lower().rstrip(".!")
        if re.search(r"(?:₹|rs\.?|inr|budget(?: of)?|under|below|within|up to)\s*[-−]\s*(?:₹|rs\.?|inr)?\s*\d|[-−]\s*₹\s*\d|[-−]\d+\s*(?:rupees?|rupaye|inr)\b",phrase):
            self.forget_offer()
            return {"route":"end","message":"Budget must be zero or greater. What budget should I use?"}
        if budget_match := BUDGET_UPDATE.fullmatch(phrase):
            amount = int(next(g for g in budget_match.groups() if g is not None).replace(",",""))
            current = None
            if "view_cart" in self.tools:
                cart = await self.call("view_cart")
                current = cart.get("budget")
                if cart.get("items") and cart["total"] > amount:
                    return {"route":"end","message":(
                        f"Your profile budget is managed in Profile settings and can't be changed directly in chat"
                        f" (currently ₹{current}). Your current cart totals ₹{cart['total']}, which is above ₹{amount}. "
                        f"To browse options within ₹{amount}, ask “Show me dishes under ₹{amount}”."
                    )}
            now_text = f" (currently ₹{current})" if current is not None else ""
            return {"route":"end","message":(
                f"Your profile budget is managed in Profile settings and can't be changed directly in chat{now_text}. "
                f"Update it in Profile to set ₹{amount}, or ask “Show me dishes under ₹{amount}” to filter your next search."
            )}
        if re.search(r"[\u0900-\u097f]",phrase):
            roman = romanize_food_request(phrase)
            if not roman:
                self.forget_offer()
                return {"route":"end","message":"Please write the dish and any restrictions in English or Roman Hindi so I can search accurately."}
            self.text = phrase = normalize_hinglish_phrase(roman)
            self.hinglish = True
        location = re.search(r"\bin ([a-z]+(?: [a-z]+)?)(?=\s+(?:under|within|below|without|for)\b|[?.!]*$)",phrase)
        if (location and re.match(r"(?:please )?(?:find|show|recommend|suggest|search|order|get me|deliver)\b",phrase)
                and not re.search(r"\b(?:minutes?|mins?|hours?)$",location[1])
                and location[1] not in {"my city","my area","my location","the city","the morning","the evening","my cart"}):
            cities = get_args(City)
            if location[1].title() not in cities or location[1].title() != self.profile_city:
                self.forget_offer()
                return {"route":"end","message":"Search uses your profile city. Supported cities are " + ", ".join(cities) + "."}
        if re.search(r"\b(?:two|multiple|different|separate) (?:different )?restaurants\b",phrase):
            return {"route":"end","message":"Each cart can contain dishes from one restaurant. Which restaurant should I use?"}
        multi = re.fullmatch(r"(?:please )?(?:suggest|recommend|show|find)(?: me)? (\d+|one|two|three|four|five|six|seven|eight|nine|ten) (?:eligible )?(?:dish|dishes|options?|meals?)",phrase)
        if multi:
            self.list_size = int(multi[1]) if multi[1].isdigit() else COUNTS[multi[1]]
            if not 1 <= self.list_size <= 10:
                return {"route":"end","message":"Choose between 1 and 10 suggestions."}
            return {"route":"contextual"}
        ordinal = re.fullmatch(r"(?:add|order|select) (?:the )?(first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)?(?: one| dish| option)?",phrase)
        if ordinal:
            index = int(ordinal[1]) if ordinal[1].isdigit() else ("first","second","third","fourth","fifth").index(ordinal[1])+1
            options = self.memory.get("options",[])
            if not 1 <= index <= len(options):
                return {"route":"end","message":"That number isn't in the current list. Which listed dish would you like?"}
            self.memory["offer"] = options[index-1]
            self.edit_quantity = None
            self.explicit_add = True
            return {"route":"reference"}
        if re.fullmatch(r"add (?:that|it)(?: to my cart)? and (?:what['’]?s my total|what is my total|(?:show|tell me) (?:my |the )?total)\??",phrase):
            self.edit_quantity = None
            self.explicit_add = True
            self.report_cart_total = True
            return {"route":"reference"}
        if MULTIPLE_EDITS.search(phrase):
            return {"route":"end","message":"Which change should I make first? I haven’t changed your cart."}
        if CLEAR_CART.fullmatch(phrase):
            await self.call("clear_cart")
            self.memory.pop("dish_id",None)
            self.memory.pop("cart_filters",None)
            return {"route":"end","message":"Aapka cart khali kar diya hai." if self.hinglish else "Your cart is empty."}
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
        if CONTEXTUAL_ASK.fullmatch(self.text.strip().rstrip(".!")) and not _EXPLICIT_QUALIFIER.search(self.text) and (
                re.search(r"\b(?:weather|rainy|now|right now|today|breakfast|morning|lunch|evening|dinner|late[- ]night|time)\b", self.text, re.I)):
            return {"route":"contextual"}
        if re.fullmatch(r"(?:where is|track|what is the status of) my (?:latest |last )?order\??", phrase):
            self.intent = provider.Intent(action="track")
            return {"route":"handle"}
        intent = named_intent(self.text)
        if intent is not None:
            self.intent = intent
            return {"route":"handle"}
        if self.hinglish and (hi_filters := parse_hinglish_discovery(self.text)):
            self.intent = provider.Intent(action="discover", filters=hi_filters)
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
        self.forget_offer()
        self.memory.pop("dish_id",None)
        self.final_events.append(("order_placed",order))
        if self.hinglish:
            return {"message":f"Order {order['order_id']} place ho gaya hai ({order['status']}). Total ₹{order['total']}."}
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

    def forget_offer(self) -> None:
        self.memory.pop("offer",None)
        self.memory.pop("options",None)

    async def reference(self, state: State) -> State:
        cart = await self.call("view_cart")
        offer = self.memory.get("offer")
        filters = dict(self.memory.get("filters",{}))
        if self.edit_quantity is not None:
            filters["quantity"] = self.edit_quantity
        if cart["items"] and self.edit_quantity is None and re.match(r"(?:please )?order\b", self.text,re.I):
            if offer and offer["restaurant_id"] != cart["restaurant_id"]:
                return {"message":"The suggestion and your cart are from different restaurants. Would you like to preview your current cart?"}
            return await self.preview()
        if offer and (self.explicit_add or not any(item["dish_id"]==offer["dish_id"] for item in cart["items"])):
            if cart["items"] and offer["restaurant_id"] != cart["restaurant_id"]:
                return {"message":"That dish is from a different restaurant. Your cart is unchanged."}
            offered_filters = constraints(filters,offer.get("relative_limits",{}),"")
            if not await self.eligible_dish(offer["restaurant_id"],offer["dish_id"],offered_filters):
                return {"message":"That suggestion no longer fits your saved preferences or requested quantity. Would you like another option?"}
            self.memory["filters"] = filters
            return await self.stage(offer["dish_id"],None,filters)
        if not offer and self.edit_quantity is None:
            return {"message":"Which dish would you like me to find for you?"}
        if not cart["items"]:
            return {"message":"Which dish would you like me to find for you?"}
        if self.edit_quantity is None:
            return await self.preview()
        hint = offer["dish_id"] if offer else self.memory.get("dish_id")
        items = [item for item in cart["items"] if item["dish_id"]==hint] if hint else cart["items"]
        if len(items)!=1:
            return {"message":"Which item in your cart should I change to that quantity?"}
        line = items[0]
        total = cart["total"] + (self.edit_quantity - line["quantity"]) * line["unit_price"]
        explicit_cap = cart.get("max_budget")
        cap = explicit_cap if explicit_cap is not None else cart.get("budget")
        if cap is not None and total > cap:
            if explicit_cap is not None:
                return {"message":f"That quantity would total ₹{total}, above your active temporary cart budget cap of ₹{explicit_cap}. Your cart is unchanged."}
            return {"message":f"That quantity would total ₹{total}, above your ₹{cap} budget. Your cart is unchanged."}
        target = line["dish_id"]
        cart_checks = {k:v for k,v in filters.items() if k != "max_budget"}
        if not await self.eligible_dish(cart["restaurant_id"],target,cart_checks):
            return {"message":"That quantity does not fit the current budget or other constraints. Would you like a smaller quantity?"}
        self.memory["filters"] = filters
        return await self.stage(target,target,cart_checks)

    async def handle(self, state: State) -> State:
        named_servings = bool(self.intent.filters.get("dish_name") and self.intent.filters.get("quantity"))
        action = ordering_action(self.intent.action, self.text, named_servings)
        if action=="unrelated":
            self.forget_offer()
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
            if self.hinglish:
                message = f"Aapka order {result['order_id']} abhi {result['status']} hai."
            else:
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
        if action in {"discover","order"} and not (same or cheaper or milder):
            self.forget_offer()
        elif action in {"discover","order"}:
            self.memory.pop("options",None)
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
                self.forget_offer()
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
            self.memory["offer"] = dict(selected,restaurant_name=restaurant["name"],relative_limits=relative_limits)
            quantity = f.get("quantity",1)
            self.final_events.append(("recommendation",dict(selected,quantity=quantity,
                                                            eta_minutes=dish["eta_minutes"])))
            intro = {"price":"The lowest-priced match is", "rating":"A top-rated match is",
                     "eta":"The quickest match is"}.get(query.get("sort"),"I found")
            price = f"₹{dish['price']}" if quantity==1 else f"₹{dish['total_price']} for {quantity}"
            if self.hinglish:
                return {"message":f"{restaurant['name']} se {dish['name']} mila hai — {price}, lagbhag {dish['eta_minutes']} minute. Cart mein review karne ke liye “ise add karo” ya “order karo” bolein."}
            return {"message":f"{intro} {dish['name']} from {restaurant['name']} at {price}, about {dish['eta_minutes']} minutes away. Say “add that” to review it in your cart."}
        self.reset()
        self.forget_offer()
        return await self.stage(dish["id"],target,f)

    @staticmethod
    def searchable(filters: dict) -> bool:
        return any(filters.get(key) is not None and filters[key] != []
                   for key in ("dish_name","cuisine","restaurant_name","diet","max_eta","max_budget",
                               "min_price","max_price","min_spice","max_spice","excluded_allergens","sort"))

    async def stage(self, dish: str, target: str | None, filters: dict) -> State:
        args = {k:v for k,v in filters.items() if k in {"quantity","diet","excluded_allergens"}}
        args.setdefault("quantity",1)
        if target:
            cart = await self.call("replace_cart_item",old_dish_id=target,dish_id=dish,**args)
        else:
            cart = await self.call("add_to_cart",dish_id=dish,**args)
        self.memory["dish_id"] = dish
        # Keep discovery-only max_budget scoped to search; cart validates against profile budget (or explicit cart cap).
        self.memory["cart_filters"] = {k:v for k,v in filters.items() if k not in SELECTORS and k != "max_budget"}
        if self.report_cart_total:
            return {"message":f"Added to your cart. Your total is ₹{cart['total']}. Say “preview my cart” to review checkout."}
        return await self.preview()

    async def contextual(self, state: State) -> State:
        self.forget_offer()
        slot_override = next((name for name, pat in _SLOT_MATCH if pat.search(self.text)), None)
        city = self.profile_city or ""
        size = self.list_size or 3
        ctx = None if self.list_size else await asyncio.to_thread(build_context, city, slot_override=slot_override)
        saved = {k: v for k, v in self.memory.get("filters", {}).items() if k not in SELECTORS}
        self.memory["filters"] = saved
        picked: list[tuple[dict, dict]] = []
        seen_restaurants: set[str] = set()
        seen_dishes: set[str] = set()

        def collect(restaurants: list[dict]) -> None:
            for r in restaurants:
                if len(picked) >= size:
                    return
                if ctx and r["id"] in seen_restaurants:
                    continue
                for d in r["dishes"]:
                    if d["id"] in seen_dishes:
                        continue
                    seen_dishes.add(d["id"])
                    seen_restaurants.add(r["id"])
                    picked.append((r, d))
                    if ctx or len(picked) >= size:
                        break

        for cuisine in (ctx.cuisines[:3] if ctx else []):
            if len(picked) >= size:
                break
            query = dict(saved, cuisine=cuisine, sort="rating", limit=10)
            query["min_spice"] = max(saved.get("min_spice", 0), ctx.min_spice)
            query["max_spice"] = min(saved.get("max_spice", 5), ctx.max_spice)
            if query["min_spice"] > query["max_spice"]:
                query["min_spice"], query["max_spice"] = saved.get("min_spice", 0), saved.get("max_spice", 5)
            result = await self.call("search_restaurants", **query)
            collect(result.get("restaurants", []))

        if len(picked) < size:
            result = await self.call("search_restaurants", **dict(saved, sort="rating", limit=10))
            collect(result.get("restaurants", []))

        if not picked:
            return {"message": f"I couldn't find any open dishes matching your diet, allergen and budget rules right now in {city or 'your city'}."}

        self.memory["options"] = [dict(dish_id=d["id"],restaurant_id=r["id"],restaurant_name=r["name"],
                                       name=d["name"],unit_price=d["price"],spice_level=d["spice_level"])
                                  for r,d in picked]
        top_r, top_d = picked[0]
        self.memory["offer"] = {
            "dish_id": top_d["id"],
            "restaurant_id": top_r["id"],
            "restaurant_name": top_r["name"],
            "name": top_d["name"],
            "unit_price": top_d["price"],
            "spice_level": top_d["spice_level"],
            "relative_limits": {},
        }
        self.final_events.append((
            "recommendation",
            {
                "dish_id": top_d["id"],
                "restaurant_id": top_r["id"],
                "name": top_d["name"],
                "unit_price": top_d["price"],
                "spice_level": top_d["spice_level"],
                "quantity": 1,
                "eta_minutes": top_d["eta_minutes"],
            },
        ))
        lines = "\n".join(
            f"{idx}. {d['name']}\n   {r['name']} · ₹{d['price']} · ~{d['eta_minutes']} min"
            for idx, (r, d) in enumerate(picked, start=1)
        )
        return {
            "message": (
                (f"{ctx.headline} ({ctx.ist_time}):" if ctx else "Eligible dishes:") + f"\n{lines}\n"
                f"Say “add that” to review {top_d['name']} in your cart."
            )
        }

    async def run(self) -> str:
        graph = StateGraph(State)
        for name in ("classify","checkout","handle","reconcile","reference","contextual"):
            graph.add_node(name,getattr(self,name))
        graph.add_edge(START,"classify")
        graph.add_conditional_edges("classify",lambda s:s["route"],{"end":END,**{n:n for n in ("checkout","handle","reconcile","reference","contextual")}})
        for name in ("checkout","handle","reconcile","reference","contextual"):
            graph.add_edge(name,END)
        return (await graph.compile().ainvoke({},{"recursion_limit":5}))["message"]
