"""Conservative query aliases. Original catalogue text and IDs stay unchanged."""
import re

_GROUPS = (
    ("biryani", "biriyani", "biriani", "briyani", "biryanis", "biriyanis"),
    ("dosa", "dosas", "dosai"),
    ("idli", "idlis", "idly"),
    ("kebab", "kebabs", "kabab", "kababs"),
    ("curry", "curries"),
    ("combo", "combos"),
    ("sweet", "sweets"),
)
_ALIASES = {alias: group for group in _GROUPS for alias in group}
_DESSERTS = {"dessert", "desserts", "sweet", "sweets", "sweet dish", "sweet dishes"}


def dish_terms(text: str) -> list[tuple[str, ...]]:
    terms = re.findall(r"[^\W_]+", text.casefold())
    return list(dict.fromkeys(_ALIASES.get(term, (term,)) for term in terms))


def canonical_dish_name(text: str) -> str:
    return " ".join(_ALIASES.get(term, (term,))[0]
                    for term in re.findall(r"[^\W_]+", text.casefold()))


def dessert_category(text: str | None) -> bool:
    return bool(text and text.strip().casefold() in _DESSERTS)
