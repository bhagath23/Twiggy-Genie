"""Resolve clear chat commands without relying on provider interpretation."""
import re

from backend.app.agent.provider import Intent

COUNTS = {word: count for count, word in enumerate(
    ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"))}
COUNT = r"[-+]?\d+(?:\.\d+)?(?![\w.])|" + "|".join(COUNTS)
SAME_RESTAURANT = re.compile(r"\b(?:from|at) (?:the )?same (?:restaurant|place|venue)\b", re.I)
MULTIPLE_EDITS = re.compile(
    r"\b(?:add|remove|replace|swap|change|delete)\b.+"
    r"(?:\b(?:and|then|but|also)\b|[,;])\s*(?:then\s+)?(?:add|remove|replace|swap|change|delete)\b",
    re.I,
)
_QUALIFIERS = re.compile(
    r"[?;:!₹]|\b(?:and|or|but|then|if|unless|for|in|with|under|below|within|budget|rupees?|inr|"
    r"allerg\w*|avoid|no|not|never|don't|don’t|without|exclude|cheaper|cheapest|"
    r"milder|less spicy|fastest|best|something|anything|options?|minutes?|"
    r"cart|my|me|this|that|it|some|please|maybe|could|should|would)\b",
    re.I,
)
_NAMED = re.compile(r"(?:please\s+)?(find and add|find|add|remove)\s+(.+)", re.I)


def command_text(text: str) -> str:
    return re.sub(r"^\s*\d+[.)]\s+(?=[A-Za-z])", "", text.strip()).strip()


def count_value(value: str) -> int | float:
    return COUNTS[value.lower()] if value.isalpha() else float(value)


def named_intent(text: str) -> Intent | None:
    """Parse literal item commands. Qualified and conversational requests use the provider."""
    match = _NAMED.fullmatch(text.rstrip(".!"))
    if not match:
        return None
    verb, body = match[1].lower(), match[2]
    if verb == "remove":
        body = re.sub(r"\s+from (?:my |the )?cart$", "", body, flags=re.I)
    elif verb.endswith("add"):
        body = re.sub(r"\s+to (?:my |the )?cart$", "", body, flags=re.I)
    explicit_count = re.match(rf"({COUNT})\s+", body, re.I)
    filters: dict = {}
    if explicit_count:
        filters["quantity"] = count_value(explicit_count[1])
        body = body[explicit_count.end():]
    elif verb == "remove" and re.match(r"(?:a|an)\s+", body, re.I):
        filters["quantity"] = 1
    body = re.sub(r"^(?:a|an|the)\s+", "", body, flags=re.I)
    body = SAME_RESTAURANT.sub("", body).strip()
    if not any(c.isalpha() for c in body) or _QUALIFIERS.search(body):
        return None
    if verb == "remove":
        return Intent(action="remove", filters=filters, target=body) if len(body) <= 120 else None
    parts = re.split(r"\s+(?:from|at)\s+", body, maxsplit=1, flags=re.I)
    if any(not part or len(part) > 120 for part in parts):
        return None
    filters["dish_name"] = parts[0]
    if len(parts) == 2:
        filters["restaurant_name"] = parts[1]
    return Intent(action="discover" if verb == "find" else "order", filters=filters)
