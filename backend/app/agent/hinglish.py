"""Deterministic Hinglish (Romanized Hindi-English) detection and normalization."""
from __future__ import annotations

import re

HINGLISH_COUNTS: dict[str, int] = {
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "che": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
}

HINGLISH_APPROVAL = {
    "haan",
    "ha",
    "haanji",
    "ji haan",
    "haan confirm karo",
    "haan order confirm karo",
    "haan order place karo",
    "haan order kar do",
    "order confirm karo",
    "order confirm kar do",
    "order place karo",
    "confirm karo",
    "confirm kar do",
    "theek hai order confirm karo",
}

HINGLISH_REJECT = {
    "nahi",
    "nahin",
    "na",
    "mat karo",
    "order mat karo",
    "nahi order mat karo",
    "nahin order mat karo",
    "cancel checkout",
    "rehne do",
    "mat order karo",
    "nahi chahiye",
}

HINGLISH_AMBIGUOUS = {"shayad", "dekhte hain", "pata nahi", "sochta hoon", "sochti hoon", "hmm"}

_HINGLISH_MARKER = re.compile(
    r"\b(?:mujhe|mujhko|mera|meri|mere|chahiye|dikhao|dikha|batao|karo|kar\s+do|kardo|"
    r"khali|rupaye|rupye|andar|bina|teekha|tikha|sasta|isse|wala|wali|kuch|haan|nahi|nahin|"
    r"mat|kahan|hai|hain|mera\s+order|hatao|hatado|badlo|badal|ek|do|teen|char|chaar|paanch|shayad)\b",
    re.I,
)

_NEGATION_RE = re.compile(r"\b(?:mat|nahi|nahin|na)\s+(?:order|confirm|approve|place|karo)\b|\border\s+mat\s+karo\b", re.I)

_CLEAR_CART_HI = re.compile(r"^(?:please\s+)?(?:mera\s+|apna\s+)?cart\s+(?:khali|empty|clear|saaf)\s*(?:kar\s*do|kardo|karo)?$", re.I)
_ADD_REF_HI = re.compile(r"^(?:please\s+)?(?:ise|isko|yeh|ye)\s+(?:cart\s+(?:mein|me)\s+)?add\s*(?:kar\s*do|kardo|karo)$", re.I)
_TRACK_HI = re.compile(r"^(?:please\s+)?(?:mera\s+|latest\s+)?order\s+(?:kahan|kidhar|status)\s*(?:hai|batao|dikhao)?\??$", re.I)
_CANCEL_ORDER_HI = re.compile(r"^(?:please\s+)?(?:mera\s+|latest\s+)?order\s+cancel\s*(?:kar\s*do|kardo|karo)?$", re.I)
_CHEAPER_HI = re.compile(r"^(?:isse\s+|aur\s+)?sasta\s*(?:wala|wali|kuch)?\s*(?:dikhao|chahiye|batao)?\??$", re.I)
_MILDER_HI = re.compile(r"^(?:isse\s+|aur\s+)?kam\s+(?:teekha|tikha|spicy)\s*(?:wala|wali|kuch)?\s*(?:dikhao|chahiye|batao)?\??$", re.I)
_QTY_EDIT_HI = re.compile(r"^(?:please\s+)?(?:isko\s+|ise\s+|quantity\s+)?(ek|do|teen|char|chaar|paanch|panch|chhe|che|saat|aath|nau|das|\d+)\s*(?:kar\s*do|kardo|karo)$", re.I)
_ALLERGEN_NO_HI = re.compile(r"\b(peanuts?|groundnuts?|tree[ _-]nuts?|dairy|milk|shellfish|gluten|soy[a]?)\s+ke\s+bina\b", re.I)
_BUDGET_UNDER_HI = re.compile(r"(?:(?:₹|rs\.?|inr)\s*)?\b(\d[\d,]*)\s*(?:₹|rupaye|rupye|rupees?|rs\.?|inr)?\s+ke\s+(?:andar|neeche|niche|under)\b", re.I)
_BUDGET_UNDER_EN = re.compile(r"\b(?:under|below)\s*(?:₹|rs\.?|inr)?\s*(\d[\d,]*)\b", re.I)
_UNDER_BUDGET_HI = re.compile(r"\b(\d[\d,]*)\s*(?:₹|rupaye|rupye|rupees?|rs\.?|inr)\b", re.I)


def is_hinglish(text: str) -> bool:
    return bool(_HINGLISH_MARKER.search(text or ""))


def is_hinglish_reject(phrase: str) -> bool:
    clean = re.sub(r"[,.;!?]+", " ", phrase.lower()).strip()
    clean = re.sub(r"\s+", " ", clean)
    return clean in HINGLISH_REJECT or bool(_NEGATION_RE.search(clean))


def is_hinglish_approval(phrase: str) -> bool:
    if is_hinglish_reject(phrase):
        return False
    clean = re.sub(r"[,.;!?]+", " ", phrase.lower()).strip()
    clean = re.sub(r"\s+", " ", clean)
    return clean in HINGLISH_APPROVAL


def is_hinglish_ambiguous(phrase: str) -> bool:
    clean = re.sub(r"[,.;!?]+", " ", phrase.lower()).strip()
    return clean in HINGLISH_AMBIGUOUS


def normalize_hinglish_phrase(text: str) -> str:
    """Normalize common Hinglish food commands to English equivalents for deterministic parsing."""
    raw = text.strip().rstrip(".!?")
    if _CLEAR_CART_HI.fullmatch(raw):
        return "clear my cart"
    if _ADD_REF_HI.fullmatch(raw):
        return "add that"
    if _TRACK_HI.fullmatch(raw):
        return "where is my order?"
    if _CANCEL_ORDER_HI.fullmatch(raw):
        return "cancel my order"
    if _CHEAPER_HI.fullmatch(raw):
        return "show something cheaper"
    if _MILDER_HI.fullmatch(raw):
        return "show something less spicy"
    if m := _QTY_EDIT_HI.fullmatch(raw):
        token = m[1].lower()
        count = HINGLISH_COUNTS.get(token, token)
        return f"make it {count}"

    out = text
    out = _ALLERGEN_NO_HI.sub(lambda m: f"without {m[1]}", out)
    out = _BUDGET_UNDER_HI.sub(lambda m: f"under ₹{m[1].replace(',', '')}", out)
    # Translate common trailing/helper verbs only for downstream readability.
    out = re.sub(r"\b(?:kam|thoda\s+kam)\s+(?:teekha|tikha)\b", "less spicy", out, flags=re.I)
    out = re.sub(r"\b(?:teekha|tikha)\b", "spicy", out, flags=re.I)
    out = re.sub(r"\b(?:rupaye|rupye)\b", "rupees", out, flags=re.I)
    return out


def romanize_food_request(text: str) -> str | None:
    """Translate a fully recognized food request; never drop unknown constraints."""
    words = {"मुझे":"mujhe","रुपये":"rupaye","रुपए":"rupaye","के":"ke","अंदर":"andar",
             "डोसा":"dosa","इडली":"idli","पनीर":"paneer","पराठा":"paratha","बिरयानी":"biryani",
             "चाहिए":"chahiye","दिखाओ":"dikhao"}
    tokens = text.rstrip("।?!").split()
    if any(token not in words and not token.isdecimal() for token in tokens):
        return None
    return " ".join(words.get(token,token) for token in tokens)


def parse_hinglish_discovery(text: str) -> dict | None:
    """Deterministically extract simple Hinglish discovery filters without an LLM call."""
    if not is_hinglish(text):
        return None
    low = text.casefold()
    # Skip if it looks like an explicit cart mutation or order tracking/cancellation.
    if re.search(r"\b(?:cart|order|cancel|hatao|hatado|badlo|badal|replace|swap|remove)\b", low):
        return None
    if not re.search(r"\b(?:dikhao|dikha|chahiye|batao|suggest|find|kuch)\b", low):
        return None

    filters: dict = {}
    if m := (_BUDGET_UNDER_HI.search(text) or _BUDGET_UNDER_EN.search(text)):
        filters["max_budget"] = max(0, int(m[1].replace(",", "")) - 1)
    elif re.search(r"\b(?:under|below|andar)\b", low) and (m := _UNDER_BUDGET_HI.search(text)):
        filters["max_budget"] = max(0, int(m[1].replace(",", "")) - 1)

    if re.search(r"\b(?:kam|thoda\s+kam)\s+(?:teekha|tikha|spicy)\b", low):
        filters["max_spice"] = 2
    elif re.search(r"\b(?:teekha|tikha|spicy)\b", low):
        filters["min_spice"] = 3

    allergens = re.findall(r"\b(peanuts?|groundnuts?|tree[ _-]nuts?|dairy|milk|shellfish|gluten|soy[a]?)\b", low)
    if allergens and re.search(r"\b(?:bina|without|no|avoid|allerg\w*)\b", low):
        filters["excluded_allergens"] = allergens

    if re.search(r"\b(?:sasta|cheapest)\b", low):
        filters["sort"] = "price"
    elif re.search(r"\b(?:jaldi|fastest|quickest)\b", low):
        filters["sort"] = "eta"

    # Extract a clear dish name if present.
    dish_candidates = (
        "dosa", "idli", "biryani", "paneer", "paratha", "khichdi", "chole",
        "bhaji", "pav bhaji", "samosa", "noodles", "salad", "bowl", "vada",
        "upma", "pulao", "tikka", "korma", "dal", "roti", "naan", "halwa", "rasmalai",
    )
    for dish in dish_candidates:
        if re.search(rf"\b{re.escape(dish)}\b", low):
            filters["dish_name"] = dish
            break

    return filters if filters else None
