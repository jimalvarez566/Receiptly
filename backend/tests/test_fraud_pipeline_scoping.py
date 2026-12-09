import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models import Membership, Tenant
from app.models.policy_rule import PolicyRule
from app.models.receipt import Receipt
from app.services.duplicate_detector import HASH_PREFIX, detect_duplicates
from app.services.fraud_detection_pipeline import run_fraud_pipeline
from app.services.policy_defaults import build_default_rules
from app.services.policy_validator import validate_receipt


async def _tenant(db_session, name):
    t = Tenant(name=name, created_by_user_id=uuid.uuid4())
    db_session.add(t)
    await db_session.flush()
    db_session.add(Membership(tenant_id=t.id, user_id=t.created_by_user_id, role="admin"))
    await db_session.flush()
    return t


async def _receipt(db_session, tenant_id, submitted_by_user_id=None, **kw):
    r = Receipt(
        image_path="x",
        tenant_id=tenant_id,
        submitted_by_user_id=submitted_by_user_id or uuid.uuid4(),
        status="pending",
        **kw,
    )
    db_session.add(r)
    await db_session.flush()
    return r


async def test_policy_rules_do_not_cross_tenants(db_session):
    a = await _tenant(db_session, "A")
    b = await _tenant(db_session, "B")
    # Tenant A has a strict amount limit; Tenant B has none.
    db_session.add(PolicyRule(
        tenant_id=a.id, rule_name="cap", rule_type="amount_limit",
        severity="high", parameters={"limit": 10}, is_active=True,
    ))
    await db_session.flush()

    r_b = await _receipt(db_session, b.id, amount=Decimal("500.00"), merchant="Widgets Inc")
    flags_b = await validate_receipt(r_b, db_session)
    assert flags_b == []  # A's rule must not touch B's receipt

    r_a = await _receipt(db_session, a.id, amount=Decimal("500.00"), merchant="Widgets Inc")
    flags_a = await validate_receipt(r_a, db_session)
    assert any(f.flag_type == "policy_violation" for f in flags_a)


async def test_short_window_duplicate_does_not_cross_tenants(db_session):
    a = await _tenant(db_session, "A")
    b = await _tenant(db_session, "B")
    rule_params = {"window_hours": 48, "amount_tolerance_pct": 10}
    db_session.add(PolicyRule(
        tenant_id=b.id, rule_name="swd", rule_type="short_window_duplicate",
        severity="high", parameters=rule_params, is_active=True,
    ))
    await db_session.flush()

    # The same user submits to both businesses, so only the tenant filter
    # separates the receipts.
    shared_user = uuid.uuid4()
    # Receipt.created_at maps to TIMESTAMP WITHOUT TIME ZONE, so use naive UTC.
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # An older, matching receipt — but in Tenant A.
    await _receipt(
        db_session, a.id, submitted_by_user_id=shared_user, merchant="Cafe Nero",
        amount=Decimal("20.00"), created_at=now,
    )
    r_b = await _receipt(
        db_session, b.id, submitted_by_user_id=shared_user, merchant="Cafe Nero",
        amount=Decimal("20.00"), created_at=now,
    )
    flags_b = await validate_receipt(r_b, db_session)
    assert flags_b == []  # the match is in another tenant


async def test_short_window_duplicate_matches_within_same_tenant(db_session):
    b = await _tenant(db_session, "B")
    db_session.add(PolicyRule(
        tenant_id=b.id, rule_name="swd", rule_type="short_window_duplicate",
        severity="high", parameters={"window_hours": 48, "amount_tolerance_pct": 10},
        is_active=True,
    ))
    await db_session.flush()

    user = uuid.uuid4()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    older = await _receipt(
        db_session, b.id, submitted_by_user_id=user, merchant="Cafe Nero",
        amount=Decimal("20.00"), created_at=now,
    )
    newer = await _receipt(
        db_session, b.id, submitted_by_user_id=user, merchant="Cafe Nero Downtown",
        amount=Decimal("20.50"), created_at=now,
    )
    flags = await validate_receipt(newer, db_session)
    assert len(flags) == 1
    assert flags[0].flag_type == "policy_violation"
    assert flags[0].details["matching_receipt_id"] == older.id


async def test_short_window_duplicate_ignores_other_submitters(db_session):
    b = await _tenant(db_session, "B")
    db_session.add(PolicyRule(
        tenant_id=b.id, rule_name="swd", rule_type="short_window_duplicate",
        severity="high", parameters={"window_hours": 48, "amount_tolerance_pct": 10},
        is_active=True,
    ))
    await db_session.flush()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await _receipt(db_session, b.id, merchant="Cafe Nero", amount=Decimal("20.00"), created_at=now)
    newer = await _receipt(db_session, b.id, merchant="Cafe Nero", amount=Decimal("20.00"), created_at=now)
    assert await validate_receipt(newer, db_session) == []  # different employees


_HASH = "f" * 16  # a valid 64-bit hex pHash string


async def test_duplicate_detection_does_not_cross_tenants(db_session):
    a = await _tenant(db_session, "A")
    b = await _tenant(db_session, "B")
    await _receipt(db_session, a.id, image_hash=_HASH)
    r_b = await _receipt(db_session, b.id, image_hash=_HASH)

    flags = await detect_duplicates(r_b, db_session)
    assert flags == []  # A's identical image must be invisible to B


async def test_duplicate_detection_matches_within_same_tenant(db_session):
    b = await _tenant(db_session, "B")
    first = await _receipt(db_session, b.id, image_hash=_HASH)
    r_b = await _receipt(db_session, b.id, image_hash=_HASH)

    flags = await detect_duplicates(r_b, db_session)
    assert len(flags) == 1
    assert flags[0].flag_type == "duplicate"
    assert flags[0].details["duplicate_receipt_id"] == first.id


# ---------------------------------------------------------------------------
# Text-region hashes (prefixed) vs. older whole-photo hashes
# ---------------------------------------------------------------------------

async def test_duplicate_detection_matches_near_identical_region_hashes(db_session):
    b = await _tenant(db_session, "B")
    first = await _receipt(db_session, b.id, image_hash=HASH_PREFIX + "f" * 16)
    r_b = await _receipt(db_session, b.id, image_hash=HASH_PREFIX + "f" * 15 + "e")  # 1 bit apart

    flags = await detect_duplicates(r_b, db_session)
    assert [f.details["duplicate_receipt_id"] for f in flags] == [first.id]
    assert flags[0].details["hash_distance"] == 1


async def test_duplicate_detection_does_not_compare_hash_kinds(db_session):
    """An old whole-photo hash and a new text-region hash aren't comparable."""
    b = await _tenant(db_session, "B")
    await _receipt(db_session, b.id, image_hash=_HASH)
    r_b = await _receipt(db_session, b.id, image_hash=HASH_PREFIX + _HASH)

    assert await detect_duplicates(r_b, db_session) == []


# ---------------------------------------------------------------------------
# Categorization in the full pipeline
# ---------------------------------------------------------------------------

_SUSHI_BILL = (
    "Seaside Sushi House\n1500 Main Ave\nServer: Kai  Table 7\n"
    "Rainbow Roll 15.95\nOmakase 79.00\nTOTAL DUE 103.47\nTIP"
)


async def test_pipeline_categorizes_so_meal_limit_applies(db_session):
    """Category used to be left empty, so the default meal limit never fired."""
    t = await _tenant(db_session, "A")
    db_session.add_all(build_default_rules(t.id))
    await db_session.flush()
    r = await _receipt(
        db_session, t.id, merchant="Seaside Sushi House", amount=Decimal("103.47"),
        items={"raw_text": _SUSHI_BILL},
    )

    flags = await run_fraud_pipeline(r, db_session)

    assert r.category == "meals"
    rule_names = {f.details.get("rule_name") for f in flags}
    assert "Meal amount limit" in rule_names
    assert "Approved expense categories" not in rule_names


async def test_pipeline_recognizes_restaurant_without_keyword_in_name(db_session):
    t = await _tenant(db_session, "A")
    db_session.add_all(build_default_rules(t.id))
    await db_session.flush()
    r = await _receipt(
        db_session, t.id, merchant="Nobu", amount=Decimal("42.17"),
        items={"raw_text": "NOBU\nServer: Ana\nTable 3  Guests 2\nTOTAL 42.17\nGratuity"},
    )

    flags = await run_fraud_pipeline(r, db_session)

    assert r.category == "meals"
    assert not any(f.details.get("rule_name") == "Approved expense categories" for f in flags)


async def test_pipeline_uses_the_business_categories(db_session):
    t = await _tenant(db_session, "A")
    db_session.add(PolicyRule(
        tenant_id=t.id, rule_name="cats", rule_type="vendor_category", severity="medium",
        parameters={"allowed_categories": {"software": ["github"]}}, is_active=True,
    ))
    await db_session.flush()
    github = await _receipt(db_session, t.id, merchant="GitHub, Inc.", amount=Decimal("4.00"))
    sushi = await _receipt(
        db_session, t.id, merchant="Seaside Sushi House", amount=Decimal("20.13"),
        items={"raw_text": _SUSHI_BILL},
    )

    assert await run_fraud_pipeline(github, db_session) == []
    assert github.category == "software"

    flags = await run_fraud_pipeline(sushi, db_session)
    assert sushi.category is None  # meals isn't one of this business's categories
    assert [f.details["rule_name"] for f in flags] == ["cats"]


async def test_pipeline_categorizes_without_a_category_rule(db_session):
    """Per-category amount limits still work when the category rule is deleted."""
    t = await _tenant(db_session, "A")
    db_session.add(PolicyRule(
        tenant_id=t.id, rule_name="meal cap", rule_type="amount_limit", severity="medium",
        parameters={"category": "meals", "limit": 50}, is_active=True,
    ))
    await db_session.flush()
    r = await _receipt(
        db_session, t.id, merchant="Seaside Sushi House", amount=Decimal("103.47"),
        items={"raw_text": _SUSHI_BILL},
    )

    flags = await run_fraud_pipeline(r, db_session)
    assert r.category == "meals"
    assert [f.details["rule_name"] for f in flags] == ["meal cap"]


# ---------------------------------------------------------------------------
# Duplicates by content: another photo of the same receipt
# ---------------------------------------------------------------------------

# OCR of two real photos of one receipt (names and ids changed): flat on a
# desk, then crumpled on dark fabric. The image hashes were 16 bits apart.
_FLAT = """CAFE
CONTEMPORARY MEXICAN CAFETERIA
CAFE SOL
100 MAIN ST
ANYTOWN, CA 90000
555 010 0000
ORDER: alex
IN STORE PURCHASE
Cashier: Sam
08-Dec-2026 10:36:37A
Cajeta Latte $0.00
Iced $0.00
Whole Milk $0.00
Regular $6.69
Cafecito Tuesday -$3.35
Subtotal $3.34
Tax 7.75% $0.26
Total $3.60
CASH SALE $3.60
Cash tendered $4.00
Change $0.40
Joined our loyalty program yet?
Scan the QR code below to earn loyalty points
for this order.
Online: https://clover.com/p
/X7KD4PLM2QZ8R
Clover ID: MNOPQ3RSTUVWX
Payment X7KD4PLM2QZ8R
Clover Privacy Policy
https://clover.com/privacy"""

_CRUMPLED = """CAFÉ
CONTEM-PORARY MENICAN CAFETERIA
CAFE SOL
100 MAIN ST
ANYTOWN, CA 90000
555 010 0000
ORDER: alex
IN STORE PURCHASE
Cashier: Sam
08-Dec-202610:36:37A
Cajeta Latte $0.00
Iced $0.00
Whole Milk $0.00
Regular $6.69
Cafecito Tuesday -$3.35
Subtotal $3.34
Tax 7.75% $0.26
Total $3.60
CASH SALE $3.60
Cash tendered $4.00
Change $0.40
Joined our loyalty program yet?
for this order.
Online: https://clover.com/p
/X7KD4PLM2QZ8R
Clover Privacy Pollcy
https://clover.com/privacy"""

_DEC_8 = date(2026, 12, 8)


async def _printed(db_session, tenant_id, text, transaction_date=_DEC_8, amount="3.60", **kw):
    return await _receipt(
        db_session, tenant_id, amount=Decimal(amount), transaction_date=transaction_date,
        items={"raw_text": text}, **kw,
    )


async def test_content_duplicate_catches_another_photo_of_the_receipt(db_session):
    t = await _tenant(db_session, "A")
    flat = await _printed(db_session, t.id, _FLAT, image_hash=HASH_PREFIX + "0" * 16)
    crumpled = await _printed(db_session, t.id, _CRUMPLED, image_hash=HASH_PREFIX + "f" * 16)

    flags = await detect_duplicates(crumpled, db_session)

    assert len(flags) == 1
    assert flags[0].details == {"duplicate_receipt_id": flat.id, "matched_on": ["content"]}
    assert flags[0].confidence_score == 95.0
    assert f"receipt #{flat.id}" in flags[0].description


async def test_content_duplicate_needs_no_image_hash(db_session):
    t = await _tenant(db_session, "A")
    flat = await _printed(db_session, t.id, _FLAT)
    crumpled = await _printed(db_session, t.id, _CRUMPLED)
    assert [f.details["duplicate_receipt_id"] for f in await detect_duplicates(crumpled, db_session)] == [flat.id]


async def test_image_and_content_match_make_one_flag(db_session):
    t = await _tenant(db_session, "A")
    flat = await _printed(db_session, t.id, _FLAT, image_hash=HASH_PREFIX + "f" * 16)
    again = await _printed(db_session, t.id, _FLAT, image_hash=HASH_PREFIX + "f" * 15 + "e")

    flags = await detect_duplicates(again, db_session)

    assert len(flags) == 1
    assert flags[0].details == {
        "duplicate_receipt_id": flat.id, "matched_on": ["image", "content"], "hash_distance": 1,
    }
    assert "same total, date and time" in flags[0].description


async def test_same_order_at_another_time_is_not_a_duplicate(db_session):
    """The same latte, same price, later the same day."""
    t = await _tenant(db_session, "A")
    await _printed(db_session, t.id, _FLAT)
    later = await _printed(db_session, t.id, _FLAT.replace("10:36:37A", "2:05:12P"))
    assert await detect_duplicates(later, db_session) == []


async def test_same_order_on_another_day_is_not_a_duplicate(db_session):
    t = await _tenant(db_session, "A")
    await _printed(db_session, t.id, _FLAT)
    next_day = await _printed(
        db_session, t.id, _FLAT.replace("08-Dec-2026", "09-Dec-2026"),
        transaction_date=date(2026, 12, 9),
    )
    assert await detect_duplicates(next_day, db_session) == []


async def test_without_dates_the_time_must_match_to_the_second(db_session):
    t = await _tenant(db_session, "A")
    minutes = _FLAT.replace("08-Dec-2026 10:36:37A", "10:36")
    first = await _printed(db_session, t.id, minutes, transaction_date=None)
    second = await _printed(db_session, t.id, minutes, transaction_date=None)
    assert await detect_duplicates(second, db_session) == []

    seconds = _FLAT.replace("08-Dec-2026 ", "")
    third = await _printed(db_session, t.id, seconds, transaction_date=None)
    fourth = await _printed(db_session, t.id, seconds, transaction_date=None)
    assert [f.details["duplicate_receipt_id"] for f in await detect_duplicates(fourth, db_session)] == [third.id]
    assert first.id not in {f.details["duplicate_receipt_id"] for f in await detect_duplicates(fourth, db_session)}


async def test_another_store_with_the_same_total_date_and_time_is_not_a_duplicate(db_session):
    t = await _tenant(db_session, "A")
    await _printed(db_session, t.id, _FLAT)
    other_store = await _printed(
        db_session, t.id,
        "SHELL\nPUMP 4\nUNLEADED\n1.04 GAL\n08-Dec-2026 10:36:37A\nTOTAL $3.60\nVISA ****1234",
    )
    assert await detect_duplicates(other_store, db_session) == []


async def test_content_duplicate_does_not_cross_tenants(db_session):
    a = await _tenant(db_session, "A")
    b = await _tenant(db_session, "B")
    await _printed(db_session, a.id, _FLAT)
    theirs = await _printed(db_session, b.id, _CRUMPLED)
    assert await detect_duplicates(theirs, db_session) == []


async def test_short_window_duplicate_ignores_accents(db_session):
    """OCR read 'CAFE' on one photo and 'CAFÉ' on the other."""
    t = await _tenant(db_session, "A")
    db_session.add(PolicyRule(
        tenant_id=t.id, rule_name="swd", rule_type="short_window_duplicate",
        severity="high", parameters={"window_hours": 48, "amount_tolerance_pct": 10},
        is_active=True,
    ))
    await db_session.flush()
    user = uuid.uuid4()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="CAFE",
                   amount=Decimal("3.60"), created_at=now)
    second = await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="CAFÉ",
                            amount=Decimal("3.60"), created_at=now)
    assert len(await validate_receipt(second, db_session)) == 1


async def _swd_business(db_session):
    t = await _tenant(db_session, "A")
    db_session.add(PolicyRule(
        tenant_id=t.id, rule_name="swd", rule_type="short_window_duplicate",
        severity="high", parameters={"window_hours": 48, "amount_tolerance_pct": 10},
        is_active=True,
    ))
    await db_session.flush()
    return t


async def test_short_window_is_measured_from_the_receipts_submission(db_session):
    """Two months ago, submitted three hours apart: re-analysis still finds the pair."""
    t = await _swd_business(db_session)
    user = uuid.uuid4()
    then = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=60)
    first = await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="Olive Garden",
                           amount=Decimal("71.20"), created_at=then)
    second = await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="Olive Garden",
                            amount=Decimal("68.90"), created_at=then + timedelta(hours=3))

    [flag] = await validate_receipt(second, db_session)
    assert flag.details["matching_receipt_id"] == first.id
    # The earlier receipt isn't flagged for one submitted after it
    assert await validate_receipt(first, db_session) == []


async def test_short_window_ignores_receipts_outside_the_window(db_session):
    t = await _swd_business(db_session)
    user = uuid.uuid4()
    then = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=60)
    await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="Olive Garden",
                   amount=Decimal("71.20"), created_at=then)
    later = await _receipt(db_session, t.id, submitted_by_user_id=user, merchant="Olive Garden",
                           amount=Decimal("71.20"), created_at=then + timedelta(hours=49))
    assert await validate_receipt(later, db_session) == []


# ---------------------------------------------------------------------------
# Image matches the printed details rule out
# ---------------------------------------------------------------------------

_SAME_PICTURE = HASH_PREFIX + "c" * 16


@pytest.mark.parametrize("change", [
    {"amount": Decimal("4.10")},                                  # another total
    {"transaction_date": date(2026, 12, 9)},                      # another day
    {"text": _FLAT.replace("10:36:37A", "2:15:09P")},             # another time
])
async def test_image_match_ruled_out_by_printed_details(db_session, change):
    """Same store, same layout: the same coffee order on another day hashes alike."""
    t = await _tenant(db_session, "A")
    await _printed(db_session, t.id, _FLAT, image_hash=_SAME_PICTURE)
    other = await _printed(
        db_session, t.id, change.get("text", _FLAT),
        transaction_date=change.get("transaction_date", _DEC_8),
        amount=str(change.get("amount", "3.60")), image_hash=_SAME_PICTURE,
    )
    assert await detect_duplicates(other, db_session) == []


async def test_image_match_stands_when_details_were_not_read(db_session):
    """OCR read nothing on the re-upload: the picture is the only evidence."""
    t = await _tenant(db_session, "A")
    first = await _printed(db_session, t.id, _FLAT, image_hash=_SAME_PICTURE)
    unread = await _receipt(db_session, t.id, image_hash=_SAME_PICTURE)
    flags = await detect_duplicates(unread, db_session)
    assert [f.details["duplicate_receipt_id"] for f in flags] == [first.id]
    assert flags[0].details["matched_on"] == ["image"]
