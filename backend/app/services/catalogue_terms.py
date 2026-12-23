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


def _one_edit(left: str, right: str) -> bool:
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    short, long = sorted((left, right), key=len)
    return len(long) == len(short) + 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def unique_correction(name: str, names: list[str]) -> str | None:
    """Correct at most one unknown word to an unambiguous catalogue spelling."""
    words = canonical_dish_name(name).split()
    vocabulary = {word for candidate in names for word in canonical_dish_name(candidate).split()}
    missing = {word for word in words if word not in vocabulary}
    if len(missing) != 1:
        return None
    typo = missing.pop()
    if len(typo) < 4:
        return None
    options = [word for word in vocabulary if _one_edit(typo, word)]
    if len(options) != 1:
        return None
    return " ".join(options[0] if word == typo else word for word in words)
