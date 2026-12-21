from collections.abc import Iterable

DIETS = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"},
         "nonveg": {"veg", "egg", "nonveg"}}
ALIASES = {"peanuts": "peanut", "eggs": "egg", "tree_nuts": "tree_nut",
           "milk": "dairy", "soya": "soy", "groundnut": "peanut", "groundnuts": "peanut"}
SUPPORTED = {"peanut", "egg", "tree_nut", "dairy", "soy", "shellfish", "gluten"}


def normalize_allergens(values: object) -> list[str]:
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("Expected a list of up to 32 allergens")
    result = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("Invalid allergen")
        key = "_".join(value.strip().lower().replace("-", " ").split())
        key = ALIASES.get(key, key)
        if key not in SUPPORTED:
            raise ValueError("Unsupported allergen")
        if key not in result:
            result.append(key)
    return result


def diet_allows(diet: str, dish_type: str, jain_friendly: bool) -> bool:
    return dish_type in DIETS[diet] and (diet != "jain" or jain_friendly)


def allergens_allow(excluded: set[str], dish_allergens: Iterable[str]) -> bool:
    return excluded.isdisjoint(dish_allergens)
