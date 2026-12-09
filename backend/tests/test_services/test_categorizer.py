"""Unit tests for categorizer.classify (no database)."""
import pytest

from app.services.categorizer import _DEFAULT_CATEGORIES, classify

DEFAULTS = _DEFAULT_CATEGORIES


def _category(merchant, text="", categories=DEFAULTS):
    return classify(merchant, text, categories).category


# ---------------------------------------------------------------------------
# Restaurants
# ---------------------------------------------------------------------------

def test_restaurant_named_with_a_keyword():
    assert _category("Seaside Sushi House") == "meals"


def test_restaurant_without_a_keyword_is_recognized_from_the_bill():
    """Most restaurants aren't named '... Restaurant'; the bill gives them away."""
    text = """OLIVE GARDEN
    Server: Amy   Table 12   Guests: 2
    Chicken Alfredo      21.99
    Subtotal 21.99  Tax 1.76  Total 23.75
    Tip ______"""
    result = classify("OLIVE GARDEN", text, DEFAULTS)
    assert result.category == "meals"
    assert {"sign:server", "sign:table", "sign:guest", "sign:tip"} <= set(result.evidence)


@pytest.mark.parametrize("merchant", [
    "The Capital Grille",       # 'grille', not 'grill'
    "Pizzeria Uno",
    "La Taqueria",
    "Joe's Steakhouse",
    "Cafe Lumiere",
    "Café Lumière",             # accents
    "McDonald's",               # possessive
    "Tacos El Gordo",           # plural
    "STARBUCKSCOFFEE",          # OCR ran the words together
])
def test_restaurant_names(merchant):
    assert _category(merchant) == "meals"


@pytest.mark.parametrize("text", [
    "PANERA BREAD\nOrder #732\nDINE IN\n1 Turkey Sandwich $11.29\n1 Iced Coffee $3.29",
    "SHAKE SHACK\nOrder #353\nTO GO\n1 Shake $6.29\n1 ShackBurger $8.89",
])
def test_counter_service_order_is_a_meal(text):
    """'Dine in' or 'To go' is enough on its own: little else on these marks food."""
    assert _category(text.split("\n")[0], text) == "meals"


def test_fast_food_order_signs():
    text = "ORDER 41\nDINE IN\n1 Burrito Bowl 11.45\n1 Chips 2.25\nTOTAL 14.37"
    assert _category("CHIPOTLE", text) == "meals"


# ---------------------------------------------------------------------------
# Travel and supplies
# ---------------------------------------------------------------------------

def test_hotel_folio():
    text = "GUEST FOLIO\nArrival 03/02 Departure 03/04\nRoom Rate 189.00\n2 Nights"
    assert _category("The Langham", text) == "travel"


def test_fuel_receipt():
    text = "PUMP 4\nUNLEADED\n11.203 GALLONS @ 3.459\nFUEL TOTAL 38.75"
    assert _category("Shell", text) == "travel"


def test_office_supplies():
    text = "COPY PAPER 10 REAM 54.99\nBIC PENS 12PK 6.49\nTONER BLACK 89.99"
    assert _category("Corner Stationers", text) == "supplies"


def test_merchant_keyword_wins_over_a_few_signs():
    """A Target run that includes a towel and a coffee isn't a hotel or a meal."""
    text = "TARGET\nRoom Essentials Towel 6.00\nStarbucks Latte 5.25\nTOTAL 11.25"
    assert _category("TARGET", text) == "supplies"


# ---------------------------------------------------------------------------
# OCR picked the wrong merchant line
# ---------------------------------------------------------------------------

def test_store_name_in_header_when_merchant_misread():
    """Real OCR of a handheld Target photo: a large 'each' was taken as the merchant."""
    text = "each\nTARGET\nEXPECT MORE. PAY LESS:\nEVANSVILLE -812-402-8500\nGROCERY"
    result = classify("each", text, DEFAULTS)
    assert result.category == "supplies"
    assert result.evidence == ["header:target"]


def test_header_stops_at_the_first_priced_line():
    """No store header was read: item lines aren't the store's name."""
    text = "PIZZA 7.99\nCOFFEE 9.49\nRESTAURANT GIFT CARD 25.00"
    assert classify(None, text, DEFAULTS).category is None


def test_header_word_counts_once_when_merchant_matched():
    result = classify("TARGET", "TARGET\nEXPECT MORE. PAY LESS:", DEFAULTS)
    assert result.points == 3
    assert result.evidence == ["name:target"]


def test_address_in_header_does_not_outvote_the_bill():
    """'Delta' (an airline keyword) in the street address vs. a restaurant bill."""
    text = "NOBU\n100 Delta Ave\nLos Angeles CA\nServer: Ana\nTable 3\nTip"
    assert _category("NOBU", text) == "meals"


# ---------------------------------------------------------------------------
# Not enough evidence
# ---------------------------------------------------------------------------

def test_unrelated_merchant_has_no_category():
    assert _category("Glow Day Spa", "Massage 60 min 120.00\nTOTAL 120.00") is None


def test_one_stray_sign_is_not_enough():
    assert _category("Joe's Garage", "Labor 80.00\nTip 10.00") is None


def test_grocery_items_are_not_a_meal():
    """Food on a supermarket receipt isn't restaurant evidence."""
    text = "DIGIORNO PIZZA 7.99\nFOLGERS COFFEE 9.49\nORANGE JUICE 3.99\nBAGELS 4.29"
    assert _category("Kroger", text) is None


@pytest.mark.parametrize("merchant", [
    "The Dinner Bell",   # 'inn' (travel) inside 'dinner'
    "Pink's Hot Dogs",   # 'ink' (supplies) inside 'pink'
    "Hale & Hearty Soups",  # 'ups' (supplies) inside 'soups'
])
def test_short_keywords_match_whole_words_only(merchant):
    assert _category(merchant) is None


def test_nothing_read():
    assert classify(None, "", DEFAULTS).category is None
    assert classify(None, None, DEFAULTS).category is None


# ---------------------------------------------------------------------------
# The business's own categories
# ---------------------------------------------------------------------------

def test_custom_category_from_business_keywords():
    categories = {**DEFAULTS, "software": ["github", "adobe"]}
    assert _category("GitHub, Inc.", categories=categories) == "software"


def test_renamed_standard_category_keeps_builtin_vocabulary():
    categories = {"dining": ["olive garden"], "travel": ["hotel"]}
    text = "Server: Amy\nTable 4\nTip"
    assert _category("Nobu", text, categories) == "dining"


def test_only_the_business_categories_are_chosen():
    """A restaurant isn't 'meals' for a business that has no meal category."""
    assert _category("Seaside Sushi House", "Tip", {"supplies": ["staples"]}) is None
