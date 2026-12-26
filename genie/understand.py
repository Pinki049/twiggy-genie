"""Deterministic reading of the user's own words: hard limits and yes/no.

Only ever run on text typed by the user, never on tool results, so restaurant data cannot
add consent or change limits.
"""
import re

from twiggy.guardrails import normalise_allergens

_FOOD = (r"(?:dairy|milk|lactose|gluten|wheat|soya?|peanuts?|groundnuts?|tree[ _]?nuts?|nuts?|"
         r"cashews?|almonds?|eggs?|shellfish|prawns?|shrimp|crab|seafood)")
_LIST = rf"{_FOOD}(?:\s*(?:,|and|or|&|/)\s*{_FOOD})*"
_ALLERGY_PATTERNS = [
    rf"\ballerg\w*\s*(?:to|:|is|are)?\s*({_LIST})",
    rf"\b({_LIST})[\s-]*(?:allergy|allergic|intoleran\w*|free|less)\b",
]
# A strong cue blocks every food word in its clause. A weak one ("no", "not") only blocks a food word
# right after it, so "egg fried rice not too spicy" does not become an egg allergy.
_AVOID = re.compile(r"\b(allerg\w*|intoleran\w*|without|avoid\w*|can'?t|cannot|don'?t|nahi|nahin|nai|bina)\b"
                    r"|नहीं|बिना")
_WEAK_AVOID = re.compile(rf"\b(?:no|not|nothing|never|skip)\b(?:\s+[a-z]+){{0,2}}?\s+({_FOOD})\b")
_CLAUSE = re.compile(r"[.,;!?]|\bbut\b|\blekin\b")
_AMOUNT = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*k?)"
_NOT_MONEY = r"(?![\d,]|\s*(?:k\b|min|km))"
_MONEY = [re.compile(p, re.IGNORECASE) for p in (
    r"(?:under|below|within|less than|not more than|no more than|at most|max(?:imum)?(?: of)?|"
    r"budget(?: is| of)?|limit(?: is| of)?|upto|up to)\s*" + _AMOUNT + _NOT_MONEY,
    _AMOUNT + r"\s*(?:rupees?|rupaye|rs)?\s*(?:se kam|ke andar|tak|max\b|se (?:zyada|jyada) nahi)",
)]
_ETA = re.compile(r"(?:in|within|under)\s*(\d{1,3})\s*(?:min|mins|minutes)\b", re.IGNORECASE)
_HINGLISH_ETA = re.compile(r"(\d{1,3})\s*(?:min|mins|minute)s?\s*(?:mein|me|ke andar)\b", re.IGNORECASE)

_YES = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "haan", "han",
        "ha", "haanji", "ji", "please", "do", "it", "go", "ahead", "place", "order", "the", "kar",
        "karo", "do it", "proceed", "now"}
_YES_ANCHORS = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "haan",
                "han", "ha", "haanji", "proceed", "place", "go"}
_NO = re.compile(r"^\s*(no|nope|nahi|nahin|cancel|stop|don'?t|not now)\b[\s.!]*$", re.IGNORECASE)


def is_yes(text: str) -> bool:
    """True only for a bare yes. 'yes but make it two' is an edit, not consent."""
    words = re.findall(r"[a-z']+", text.lower())
    # Anything else (another script, an emoji such as ❌) might be a "no", so it is not consent.
    if re.sub(r"[a-z'\s.,!👍✅]", "", text.lower()):
        return False
    if not words or len(words) > 5 or "?" in text or re.search(r"\d", text):
        return False
    return words[0] in _YES_ANCHORS and all(w in _YES for w in words)


def is_no(text: str) -> bool:
    return bool(_NO.match(text))


def stated_limits(text: str) -> dict:
    lowered = text.lower()
    allergens: set[str] = set()
    spans = [found for pattern in _ALLERGY_PATTERNS for found in re.findall(pattern, lowered)]
    for clause in _CLAUSE.split(lowered):
        if _AVOID.search(clause):
            spans.append(clause)
        else:
            spans += _WEAK_AVOID.findall(clause)
    for span in spans:
        for word in re.findall(rf"\b({_FOOD})(?=\b|less)", span):
            word = word.replace("_", " ")
            allergens |= normalise_allergens(["tree_nut" if word.startswith("tree") else word])
    limits: dict = {}
    if allergens:
        limits["allergens"] = allergens
    if re.search(r"\bjain\b", lowered):
        limits["diet"] = "jain"
    elif re.search(r"\beggetarian\b", lowered):
        limits["diet"] = "eggetarian"
    elif re.search(r"\b(vegetarian|shakahari|pure veg|veg only|only veg|veg (?:hu|hun|hoon)|i(?:'m| am) veg)\b",
                   lowered) and \
            not re.search(r"\bnon[\s-]?veg", lowered):
        limits["diet"] = "veg"
    money = next(filter(None, (p.search(lowered) for p in _MONEY)), None)
    if money:
        amount = money.group(1).replace(",", "")
        limits["max_total"] = int(amount[:-1]) * 1000 if amount.endswith("k") else int(amount)
    eta = _ETA.search(lowered) or _HINGLISH_ETA.search(lowered)
    if eta:
        limits["max_eta"] = int(eta.group(1))
    return limits
