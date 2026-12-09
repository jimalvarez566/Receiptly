"""Expense category for a receipt, from its merchant name and printed text.

The business's "Approved expense categories" rule (``vendor_category``) names
the categories and their merchant keywords. A receipt gets the category with
the most evidence:

* a word in the merchant name: one of the category's keywords, or, for the
  standard categories, a word for that kind of business ("Grille",
  "Pizzeria", "Suites") — 3 points each;
* the same words in the receipt's first lines, where the store's name is
  printed — 2 points each. This covers OCR picking the wrong line as the
  merchant (a large "each" above "TARGET"), and is worth less because those
  lines also hold the address ("Delta Ave");
* a word printed anywhere on the receipt that marks that kind of purchase
  ("Server", "Table", "Gratuity" on a restaurant bill; "Folio", "Check out",
  "Nights" on a hotel bill) — 1 point each, or 2 for the few only that kind
  of receipt prints ("Dine in", "To go" on a counter-service order).

The printed words are what recognize most restaurants, since few are named
"... Restaurant". A category needs 2 points, so one stray word isn't enough;
with none, the receipt has no category and the rule flags it.

Words are matched whole, ignoring case, accents and punctuation, with plurals
("taco" matches "Tacos"; "inn" doesn't match "Dinner"). Merchant keywords of
five or more letters also match the start of a longer word, because OCR often
runs a merchant's name together ("STARBUCKSCOFFEE").
"""

import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.policy_rule import PolicyRule
from app.models.receipt import Receipt
from app.services.policy_defaults import DEFAULT_RULES
from app.utils.text import normalize

logger = logging.getLogger(__name__)

_NAME_POINTS = 3
_HEADER_POINTS = 2
_STRONG_SIGN_POINTS = 2
_SIGN_POINTS = 1
_MIN_POINTS = 2

# Lines at the top of the receipt text searched for the store's name
_HEADER_LINES = 3
_PRICE = re.compile(r"\d\.\d{2}\b")

# Merchant keywords this long or longer also match the start of a longer word
_PREFIX_MIN_LEN = 5

# Built-in evidence for the standard categories, so receipts are recognized
# even when the business's keyword lists miss them.
#   names: words in a merchant's name that say what kind of business it is
#   signs: words printed on that kind of receipt, chosen to be rare on others
#          (no grocery items, which a supermarket receipt would also have)
#   strong_signs: signs only that kind of receipt prints, worth a category on
#          their own: a counter-service order says "DINE IN" or "TO GO" and
#          little else that marks it as food
_BUILTIN: dict[str, dict[str, tuple[str, ...]]] = {
    "meals": {
        "names": (
            "restaurant", "cafe", "coffee", "diner", "bistro", "brasserie",
            "trattoria", "osteria", "pizzeria", "taqueria", "cantina", "grill",
            "grille", "kitchen", "eatery", "steakhouse", "bbq", "barbecue",
            "smokehouse", "sushi", "ramen", "noodle", "pho", "dumpling",
            "bakery", "deli", "bagel", "donut", "doughnut", "creamery",
            "brewery", "brewpub", "taproom", "tavern", "pub", "bar",
            "cafeteria", "canteen", "burger", "taco", "pizza", "wings",
            "sandwich", "smoothie", "boba",
        ),
        "signs": (
            "server", "waiter", "waitress", "table", "tbl", "guest", "covers",
            "gratuity", "tip", "appetizer",
            "entree", "dessert", "beverage", "burger", "fries", "burrito",
            "nuggets", "sashimi", "sushi", "ramen", "latte", "espresso",
            "cappuccino", "americano", "macchiato", "frappuccino",
        ),
        "strong_signs": (
            "dine in", "eat in", "take out", "takeout", "to go", "carry out",
            "carryout", "drive thru",
        ),
    },
    "travel": {
        "names": (
            "hotel", "motel", "inn", "suites", "resort", "lodge", "hostel",
            "airline", "airlines", "airways", "railway", "rail", "taxi", "cab",
            "limo", "limousine", "shuttle", "parking", "car rental",
            "rent a car", "fuel", "gas station",
        ),
        "signs": (
            "folio", "room rate", "room charge", "room tax", "room no",
            "room number", "nights", "arrival", "departure", "check in",
            "check out", "occupancy", "lodging", "resort fee", "flight",
            "boarding", "passenger", "fare", "itinerary", "baggage", "driver",
            "drop off", "dropoff", "mileage", "odometer", "rental agreement",
            "parking", "toll", "gallons", "unleaded", "diesel", "fuel",
        ),
    },
    "supplies": {
        "names": ("office", "stationery", "stationers", "printing"),
        "signs": (
            "paper", "printer", "toner", "ink", "cartridge", "pen", "pencil",
            "stapler", "folder", "binder", "envelope", "label", "notebook",
            "notepad", "sticky notes", "post it", "highlighter", "marker",
            "postage",
        ),
    },
}

# Other names a business might give the standard categories
_ALIASES = {
    "meal": "meals", "food": "meals", "dining": "meals", "restaurants": "meals",
    "food and drink": "meals", "food drink": "meals",
    "lodging": "travel", "transportation": "travel", "transport": "travel",
    "office supplies": "supplies", "office": "supplies", "supply": "supplies",
}

_DEFAULT_CATEGORIES: dict[str, list[str]] = next(
    r["parameters"]["allowed_categories"] for r in DEFAULT_RULES if r["rule_type"] == "vendor_category"
)


@dataclass
class Classification:
    category: str | None
    points: int = 0
    evidence: list[str] = field(default_factory=list)  # e.g. ["name:sushi", "sign:tip"]


@lru_cache(maxsize=4096)
def _pattern(term: str, prefix: bool) -> re.Pattern | None:
    term = normalize(term)
    if not term:
        return None
    tail = r"[a-z0-9]*" if prefix and len(term.replace(" ", "")) >= _PREFIX_MIN_LEN else r"(?:e?s)?"
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}{tail}(?![a-z0-9])")


def _header(raw_text: str) -> list[str]:
    """The first lines of the receipt, stopping at the first priced line.

    The store's name and address carry no prices; stopping there keeps item
    lines ("PIZZA 7.99") out when OCR read no header at all.
    """
    header = []
    for line in raw_text.splitlines():
        if _PRICE.search(line) or len(header) == _HEADER_LINES:
            break
        if line.strip():
            header.append(line)
    return header


def _builtin_for(category: str) -> dict[str, tuple[str, ...]]:
    name = normalize(category)
    return _BUILTIN.get(_ALIASES.get(name, name), {})


def classify(
    merchant: str | None,
    raw_text: str | None,
    categories: dict[str, list[str]],
) -> Classification:
    """Pick the category in ``categories`` (name -> merchant keywords) with the most evidence."""
    merchant_n = normalize(merchant or "")
    text_n = normalize(raw_text or "")
    if not merchant_n and not text_n:
        return Classification(None)
    header_n = normalize(" | ".join(_header(raw_text or "")))

    best = Classification(None)
    best_key = (0, False)
    for category, keywords in categories.items():
        builtin = _builtin_for(category)
        evidence: list[str] = []
        points = 0

        names = dict.fromkeys(normalize(k) for k in [*keywords, *builtin.get("names", ())])
        for name in names:
            pat = _pattern(name, prefix=True)
            if not pat:
                continue
            if pat.search(merchant_n):
                points += _NAME_POINTS
                evidence.append(f"name:{name}")
            elif pat.search(header_n):
                points += _HEADER_POINTS
                evidence.append(f"header:{name}")

        for signs, worth in ((builtin.get("strong_signs", ()), _STRONG_SIGN_POINTS),
                             (builtin.get("signs", ()), _SIGN_POINTS)):
            for sign in signs:
                pat = _pattern(sign, prefix=False)
                if pat and pat.search(text_n):
                    points += worth
                    evidence.append(f"sign:{sign}")

        # Ties go to merchant-name evidence, then to the earlier category
        key = (points, any(e.startswith("name:") for e in evidence))
        if points >= _MIN_POINTS and key > best_key:
            best, best_key = Classification(category, points, evidence), key

    return best


async def categorize_receipt(receipt: Receipt, db: AsyncSession) -> Classification:
    """Classify a receipt against its business's approved categories.

    Uses every active ``vendor_category`` rule's categories, or the default
    categories when the business has none, so per-category amount limits work
    either way.
    """
    result = await db.execute(
        select(PolicyRule.parameters)
        .where(PolicyRule.tenant_id == receipt.tenant_id)
        .where(PolicyRule.is_active == True)  # noqa: E712
        .where(PolicyRule.rule_type == "vendor_category")
        .order_by(PolicyRule.id)
    )
    categories: dict[str, list[str]] = {}
    for params in result.scalars():
        for name, keywords in (params or {}).get("allowed_categories", {}).items():
            categories.setdefault(name, []).extend(keywords)
    if not categories:
        categories = _DEFAULT_CATEGORIES

    items = receipt.items if isinstance(receipt.items, dict) else {}
    classification = classify(receipt.merchant, items.get("raw_text"), categories)
    logger.info(
        "Receipt %s categorized as %r (%d points: %s)",
        receipt.id, classification.category, classification.points,
        ", ".join(classification.evidence) or "no evidence",
    )
    return classification
