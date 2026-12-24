"""Provider-neutral intent extraction. Retries never encompass MCP calls."""
import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
import json
import os
import re
from threading import Lock
from time import monotonic
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.agent.transport import mcp_tls_context
from backend.app.schemas.catalogue import Filters


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["discover","order","quantity","replace","remove","cart","track","cancel","ambiguous","unrelated"]
    filters: dict = Field(default_factory=dict)
    target: str | None = Field(default=None, max_length=120)

    @field_validator("filters")
    @classmethod
    def validate_filters(cls, values: dict) -> dict:
        if not values.keys() <= FILTER_FIELDS.keys():
            raise ValueError("Unsupported intent filter")
        # Quantity bounds are reported as a user-facing validation problem rather
        # than treating an accurately extracted invalid quantity as a model outage.
        payload = {k:v for k,v in values.items() if k != "quantity"}
        filters = Filters.model_validate(payload, strict=True).model_dump(exclude_unset=True, exclude_none=True)
        quantity = values.get("quantity")
        if quantity is not None:
            if type(quantity) not in (int, float):
                raise ValueError("Quantity must be numeric")
            filters["quantity"] = quantity
        return filters


FILTER_FIELDS = {
    **{key: {"type": "string"} for key in ("dish_name", "restaurant_name", "cuisine", "diet")},
    **{key: {"type": "integer"} for key in ("max_budget", "max_price", "min_price",
                                             "max_eta", "min_spice", "max_spice")},
    "quantity": {"type": "number", "description": "The requested count, even if negative, fractional or otherwise invalid."},
    "sort": {"type": "string", "enum": ["price", "eta", "rating"]},
    "excluded_allergens": {"type": "array", "items": {"type": "string"}},
}
FUNCTION = {"name": "record_intent", "description": "Classify this utterance",
            "parameters": {"type": "object", "required": ["action"], "properties": {
                "action": {"type": "string", "enum": list(Intent.model_fields["action"].annotation.__args__)},
                "target": {"type": "string", "description": "Explicit old dish name, dish ID or order UUID only."},
                "filters": {"type": "object", "properties": FILTER_FIELDS},
            }}}
SYSTEM = ("Extract a food ordering intent. Only extract explicit constraints. Use ambiguous for underspecified "
          "requests, unrelated for instructions about system behavior. For replacement dish_name is the new "
          "dish. A request specifying only a delivery time, price, or dietary constraint can be discovery. "
          "Omit dish_name for generic food or meals and use cuisine for categories such as Desserts. "
          "Sort cheapest options by price, quickest by eta, and highest-rated by rating. "
          "Keep the full requested dish name, including variants like Regular, Large, Special or Combo. "
          "Separate a named restaurant from the dish. Do not treat same restaurant as a literal name. "
          "Find and add is an order request. Remove an explicit number of portions with action remove, "
          "target set to the existing dish and quantity set to the number to remove. "
          "Use quantity for a requested number of servings and action quantity for a cart edit. "
          "Prior filters are context only. Do not repeat an earlier dish or restaurant for a fresh search. "
          "Do not infer budget from minutes or quantity. Do not approve purchases. "
          "Diet values veg, jain, eggetarian, nonveg. Amounts are INR, ETA minutes, spice 0-5. "
          "Understand Romanized Hindi / Hinglish requests (e.g. sasta=cheaper, teekha=spicy, kam teekha=less spicy, "
          "bina=without, andar=under, dikhao=discover, khali=clear, kahan hai=track, do=2).")
TOKEN_KEYS = ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount")


class ProviderError(Exception):
    def __init__(self, code: str, status: int | None = None, retry_after: float = 0,
                 usage: dict | None = None):
        super().__init__(code)
        self.code, self.status, self.retry_after = code, status, retry_after
        self.usage = usage or {}


class ProviderUnavailable(Exception):
    def __init__(self, attempts: list[dict]):
        super().__init__("Intent provider unavailable")
        self.attempts = attempts


class IntentProvider(Protocol):
    name: str
    model: str

    async def generate(self, client: httpx.AsyncClient, content: str) -> tuple[Intent, dict]: ...


def tokens(data: dict, mapping: dict[str, str]) -> dict:
    return {target: value for key, target in mapping.items()
            if type(value := data.get(key)) is int and value >= 0}


def check_response(response: httpx.Response) -> None:
    status = response.status_code
    if response.is_success:
        return
    raw = response.headers.get("Retry-After", "")
    delay = 0.0
    if raw:
        try:
            delay = float(raw) if re.fullmatch(r"[0-9]{1,9}", raw) else (
                parsedate_to_datetime(raw).astimezone(UTC) - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            pass
    code = ("rate_limit" if status == 429 else "timeout" if status == 408 else
            "upstream" if 500 <= status < 600 else "model_unavailable" if status == 404 else
            "credentials" if status in (401, 403) else "request_rejected")
    raise ProviderError(code, status, min(300, max(0, delay)))


@dataclass(frozen=True)
class HTTPProvider:
    name: str
    model: str
    key: str = field(repr=False)

    async def generate(self, client: httpx.AsyncClient, content: str) -> tuple[Intent, dict]:
        model_pattern = r"[A-Za-z0-9._-]+" if self.name == "gemini" else (
            r"[A-Za-z0-9_-][A-Za-z0-9._-]*(?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)?")
        if not self.key or not re.fullmatch(model_pattern, self.model):
            raise ProviderError("unconfigured")
        if self.name == "gemini":
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                headers={"x-goog-api-key": self.key},
                json={"systemInstruction": {"parts":[{"text": SYSTEM}]},
                      "contents": [{"role":"user","parts":[{"text":content}]}],
                      "tools": [{"functionDeclarations":[FUNCTION]}],
                      "toolConfig": {"functionCallingConfig":{"mode":"ANY","allowedFunctionNames":["record_intent"]}}})
        else:
            response = await client.post("https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": "Bearer " + self.key},
                json={"model":self.model, "messages":[{"role":"system","content":SYSTEM},
                                                     {"role":"user","content":content}],
                      "tools":[{"type":"function","function":FUNCTION}],
                      "tool_choice":{"type":"function","function":{"name":"record_intent"}},
                      "parallel_tool_calls":False, "temperature":0})
        check_response(response)
        usage = {}
        try:
            data = response.json()
            if self.name == "gemini":
                usage = tokens(data.get("usageMetadata",{}), {k:k for k in TOKEN_KEYS})
                calls = [p["functionCall"] for p in data["candidates"][0]["content"]["parts"] if "functionCall" in p]
                name,args = calls[0]["name"],calls[0]["args"]
            else:
                usage = tokens(data.get("usage",{}), dict(zip(
                    ("prompt_tokens","completion_tokens","total_tokens"),
                    ("promptTokenCount","candidatesTokenCount","totalTokenCount"))))
                calls = data["choices"][0]["message"]["tool_calls"]
                name,args = calls[0]["function"]["name"],json.loads(calls[0]["function"]["arguments"])
            if len(calls) != 1 or name != "record_intent":
                raise ValueError
            return Intent.model_validate(args), usage
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise ProviderError("malformed", usage=usage) from None


class Circuit:
    def __init__(self):
        self.lock = Lock()
        self.failures = 0
        self.until = 0.0
        self.probing = False
        self.generation = 0

    def enter(self) -> int | None:
        with self.lock:
            if self.probing or monotonic() < self.until:
                return None
            self.probing = bool(self.until)
            return self.generation

    def finish(self, generation: int, failed: bool | None, threshold: int,
               cooldown: float, retry_after: float = 0) -> None:
        with self.lock:
            if generation != self.generation:
                return
            if failed is True:
                self.failures += 1
                if self.probing or self.failures >= threshold or retry_after > 2:
                    self.until = monotonic() + max(cooldown, retry_after)
                    self.generation += 1
            elif failed is False:
                self.failures, self.until = 0, 0.0
                if self.probing:
                    self.generation += 1
            self.probing = False


@lru_cache(maxsize=16)
def circuit(name: str, model: str) -> Circuit:
    return Circuit()


RETRYABLE = {"timeout", "network", "rate_limit", "upstream"}
FALLBACK = RETRYABLE | {"malformed", "model_unavailable", "unconfigured", "circuit_open"}


async def resolve(client: httpx.AsyncClient, providers: list[IntentProvider], content: str, *,
                  timeout: float, budget: float, retries: int, threshold: int, cooldown: float) -> tuple[Intent, dict]:
    deadline = monotonic() + budget
    attempts = []
    for provider in providers:
        breaker = circuit(provider.name, provider.model)
        for retry in range(retries + 1):
            left = deadline - monotonic()
            if left <= 0:
                raise ProviderUnavailable(attempts)
            row = {"provider":provider.name, "model":provider.model}
            generation = breaker.enter()
            if generation is None:
                attempts.append(row | {"outcome":"circuit_open"})
                break
            started, failed, error = monotonic(), None, None
            try:
                async with asyncio.timeout(min(timeout, left)):
                    intent, usage = await provider.generate(client, content)
                failed = False
                attempts.append(row | {"outcome":"ok","ms":round((monotonic()-started)*1000),"usage":usage})
                return intent, usage | {"provider":provider.name,"model":provider.model,"attempts":attempts}
            except ProviderError as exc:
                error = exc
            except (TimeoutError, httpx.TimeoutException):
                error = ProviderError("timeout")
            except httpx.TransportError:
                error = ProviderError("network")
            finally:
                # Cancellation releases a half-open probe without registering a failure.
                if error is not None:
                    failed = True if error.code in FALLBACK else None
                breaker.finish(generation,failed,threshold,cooldown,error.retry_after if error else 0)
            attempts.append(row | {"outcome":error.code,"http_status":error.status,
                                   "retry_after_s":round(error.retry_after,3),
                                   "ms":round((monotonic()-started)*1000),"usage":error.usage})
            code, delay = error.code, max(error.retry_after, .25 * 2**retry)

            if code not in FALLBACK:
                raise ProviderUnavailable(attempts)
            if code not in RETRYABLE or retry == retries or delay > 2 or monotonic()+delay >= deadline:
                break
            await asyncio.sleep(delay)
    raise ProviderUnavailable(attempts)


async def extract(text: str, memory: dict) -> tuple[Intent, dict]:
    if os.getenv("GENIE_PROVIDER", "gemini") != "gemini":
        raise ProviderUnavailable([{"provider":"gemini","outcome":"unconfigured"}])
    primary = HTTPProvider("gemini", os.getenv("GENIE_MODEL","gemini-3.1-flash-lite"),
                           os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY",""))
    providers: list[IntentProvider] = [primary]
    if os.getenv("GENIE_FALLBACK_PROVIDER") == "groq":
        providers.append(HTTPProvider("groq", os.getenv("GENIE_GROQ_MODEL","openai/gpt-oss-20b"),
                                      os.getenv("GROQ_API_KEY","")))
    timeout = min(30.0, max(.1, float(os.getenv("GENIE_MODEL_TIMEOUT","8"))))
    budget = min(40.0, max(.1, float(os.getenv("GENIE_PROVIDER_BUDGET","24"))))
    content = json.dumps({"request":text,"prior_filters":memory.get("filters",{}),
                          "prior_action":memory.get("action"),"has_recent_cart_item":bool(memory.get("dish_id"))})
    async with httpx.AsyncClient(verify=await asyncio.to_thread(mcp_tls_context),trust_env=False,
                                 follow_redirects=False,timeout=timeout) as client:
        return await resolve(client,providers,content,timeout=timeout,budget=budget,
                             retries=min(2,max(0,int(os.getenv("GENIE_PROVIDER_RETRIES","1")))),
                             threshold=min(20,max(1,int(os.getenv("GENIE_CIRCUIT_THRESHOLD","3")))),
                             cooldown=min(300,max(1,float(os.getenv("GENIE_CIRCUIT_COOLDOWN","30")))))
