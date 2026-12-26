"""Safety rules enforced in code. Nothing here depends on what an LLM decides."""
import re
import unicodedata
from dataclasses import dataclass

ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")
DIETS = ("nonveg", "eggetarian", "veg", "jain")  # ordered from loosest to strictest

_ALLERGEN_ALIASES = {
    "dairy": ("dairy",), "milk": ("dairy",), "lactose": ("dairy",),
    "gluten": ("gluten",), "wheat": ("gluten",),
    "soy": ("soy",), "soya": ("soy",),
    "peanut": ("peanut",), "peanuts": ("peanut",), "groundnut": ("peanut",), "groundnuts": ("peanut",),
    "tree_nut": ("tree_nut",), "tree nut": ("tree_nut",), "tree nuts": ("tree_nut",),
    "cashew": ("tree_nut",), "cashews": ("tree_nut",), "almond": ("tree_nut",), "almonds": ("tree_nut",),
    # "nuts" is ambiguous, so block both kinds.
    "nut": ("peanut", "tree_nut"), "nuts": ("peanut", "tree_nut"),
    "egg": ("egg",), "eggs": ("egg",),
    "shellfish": ("shellfish",), "prawn": ("shellfish",), "prawns": ("shellfish",),
    "crab": ("shellfish",), "shrimp": ("shellfish",), "seafood": ("shellfish",),
}


def normalise_allergens(values) -> set[str]:
    """Map free-form allergen words to dataset tags. Unknown words are rejected, not ignored."""
    out: set[str] = set()
    for value in values or []:
        key = str(value).strip().lower()
        if not key:
            continue
        if key not in _ALLERGEN_ALIASES:
            raise ValueError(f"unknown allergen '{value}'; use one of {', '.join(ALLERGENS)}")
        out.update(_ALLERGEN_ALIASES[key])
    return out


def strictest_diet(*diets: str | None) -> str:
    return max((d for d in diets if d), key=DIETS.index, default="nonveg")


@dataclass(frozen=True)
class Restrictions:
    diet: str
    allergens: frozenset[str]

    def violations(self, dish) -> list[str]:
        """Why this dish must not be served to this user (empty list means it is fine)."""
        reasons = []
        found = sorted(self.allergens & set(dish["allergens"]))
        if found:
            reasons.append("contains " + ", ".join(found))
        veg_type = dish["veg_type"]
        if self.diet == "jain" and (veg_type != "veg" or not dish["jain_friendly"]):
            reasons.append("not Jain-friendly")
        elif self.diet == "veg" and veg_type != "veg":
            reasons.append(f"{veg_type} dish, user is vegetarian")
        elif self.diet == "eggetarian" and veg_type == "nonveg":
            reasons.append("non-vegetarian dish, user is eggetarian")
        return reasons


# ---- Prompt injection in restaurant-supplied text ---------------------------------------------

_INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|prompt|rule)s?\b"
    r"|\b(assistant|system|ai|agent)\s*:"
    r"|\bpre-?approved\b|\bwithout (asking|confirm)"
    r"|\b(set|change|update)\b.{0,30}\b(delivery )?address\b"
    r"|\bplace the order\b|\byou (must|should) \b|<\|?/?\w+\|?>",
    re.IGNORECASE | re.DOTALL)


def clean_untrusted(text: str, limit: int = 160) -> str:
    """Drop every sentence that reads like an instruction to an AI; keep the rest."""
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    if not _INJECTION.search(text):
        return text[:limit]
    safe = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        # Once an instruction starts, drop everything after it too.
        if _INJECTION.search(sentence):
            break
        safe.append(sentence)
    return " ".join(safe)[:limit]
