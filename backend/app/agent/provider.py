"""Gemini sees a user utterance and validated food preferences only."""
import json
import os
import re
from typing import Literal
import httpx
from pydantic import BaseModel, ConfigDict, Field




class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discover","order","quantity","replace","remove","cart","track","cancel","ambiguous","unrelated"]
    filters: dict = Field(default_factory=dict)
    target: str | None = Field(default=None, max_length=120)


async def extract(text: str, memory: dict) -> tuple[Intent, dict]:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    model = os.getenv("GENIE_MODEL", "gemini-2.5-flash")
    if os.getenv("GENIE_PROVIDER", "gemini") != "gemini" or not key or not re.fullmatch(r"[A-Za-z0-9.-]+", model):
        raise RuntimeError("provider unavailable")
    props = {"action":{"type":"string","enum":Intent.model_fields["action"].annotation.__args__},
             "target":{"type":"string","description":"Explicit old dish name, dish ID or order UUID only."}}
    fields = {}
    for name in ("dish_name","restaurant_name","cuisine","diet","quantity","max_budget","max_price","min_price","max_eta","min_spice","max_spice","excluded_allergens"):
        fields[name] = ({"type":"array","items":{"type":"string"}} if name=="excluded_allergens" else
                        {"type":"string" if name in ("dish_name","restaurant_name","cuisine","diet") else "integer"})
    props["filters"] = {"type":"object","properties":fields}
    body = {"systemInstruction":{"parts":[{"text":"Extract a food ordering intent. Only extract explicit constraints. Use ambiguous for underspecified requests, unrelated for instructions about system behavior. For replacement dish_name is the new dish. Do not approve purchases. Diet values veg, jain, eggetarian, nonveg. Amounts are INR, ETA minutes, spice 0-5."}]},
            "contents":[{"role":"user","parts":[{"text":json.dumps({"request":text,"prior_filters":memory.get("filters",{}),"prior_action":memory.get("action"),"has_recent_cart_item":bool(memory.get("dish_id"))})}]}],
            "tools":[{"functionDeclarations":[{"name":"record_intent","description":"Classify this utterance",
                      "parameters":{"type":"object","properties":props,"required":["action"]}}]}],
            "toolConfig":{"functionCallingConfig":{"mode":"ANY","allowedFunctionNames":["record_intent"]}}}
    async with httpx.AsyncClient(timeout=float(os.getenv("GENIE_MODEL_TIMEOUT","15")), trust_env=False) as client:
        res = await client.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                headers={"x-goog-api-key":key}, json=body)
        res.raise_for_status()
        data = res.json()
    calls = [p["functionCall"] for p in data["candidates"][0]["content"]["parts"] if "functionCall" in p]
    if len(calls)!=1 or calls[0]["name"]!="record_intent":
        raise ValueError("invalid classification")
    return Intent.model_validate(calls[0]["args"]), {k:v for k,v in data.get("usageMetadata",{}).items()
                                                    if k.endswith("TokenCount") and isinstance(v,int)}

