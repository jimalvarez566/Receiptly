"""The synthetic business: generator invariants, seeding, evaluation, removal."""
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import Membership, Receipt, Tenant
from app.models.employee import Employee
from app.models.policy_rule import PolicyRule
from seed_synthetic_business import SUFFIX, employee_user_id, remove_business, seed_business
from synthetic.evaluate import evaluate, format_report
from synthetic.generator import PEOPLE, SCHEMES, generate

NOW = datetime(2026, 12, 9, 15, 0)


@pytest.fixture(scope="module")
def year():
    return generate(seed=2026, now=NOW)


def _printed_total(text: str) -> Decimal:
    return Decimal(re.findall(r"TOTAL \$\s*([\d.]+)", text, re.IGNORECASE)[-1])


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

def test_same_seed_same_receipts(year):
    again = generate(seed=2026, now=NOW)
    assert [(r.raw_text, r.submitted_at) for r in again] == [(r.raw_text, r.submitted_at) for r in year]
    assert [r.raw_text for r in generate(seed=7, now=NOW)] != [r.raw_text for r in year]


def test_a_year_of_receipts_from_every_employee(year):
    days = [r.transaction_date for r in year]
    assert min(days) >= NOW.date() - timedelta(days=366)
    assert max(days) < NOW.date()
    assert 350 <= len(year) <= 600
    assert set(Counter(r.person for r in year)) == {p.key for p in PEOPLE}
    assert len({d.month for d in days}) == 12


def test_submitted_after_the_purchase_and_before_now(year):
    for r in year:
        assert datetime.combine(r.transaction_date, datetime.min.time()) <= r.submitted_at <= NOW
    assert [r.submitted_at for r in year] == sorted(r.submitted_at for r in year)


def test_every_scheme_is_planted(year):
    labels = Counter(r.label for r in year)
    assert set(labels) == {"legit", *SCHEMES}
    fraud = sum(n for label, n in labels.items() if label != "legit")
    assert 0.07 <= fraud / len(year) <= 0.13


def test_printed_total_is_the_amount(year):
    for r in year:
        assert _printed_total(r.raw_text) == r.amount


def test_inflated_totals_dont_add_up(year):
    for r in (x for x in year if x.label == "inflated_total"):
        subtotal, tax, tip = (Decimal(re.search(rf"{k} \$([\d.]+)", r.raw_text).group(1))
                              for k in ("Subtotal", "Tax", "Tip"))
        assert r.amount > subtotal + tax + tip


def test_copies_repeat_an_earlier_receipt(year):
    for r in (x for x in year if x.label in ("resubmission", "shared_claim")):
        assert r.copy_of is not None and r.copy_of.label == "legit"
        assert r.submitted_at > r.copy_of.submitted_at
        assert (r.amount, r.transaction_date, r.merchant) == (
            r.copy_of.amount, r.copy_of.transaction_date, r.copy_of.merchant)
        if r.label == "shared_claim":
            assert r.person != r.copy_of.person


def test_split_checks_and_hugged_limits_stay_under_75(year):
    splits = [r for r in year if r.label == "split_purchase"]
    assert len(splits) % 2 == 0
    pairs = Counter((r.person, r.merchant, r.transaction_date) for r in splits)
    assert set(pairs.values()) == {2}
    for r in splits + [x for x in year if x.label == "threshold_hugging"]:
        assert Decimal("60") < r.amount < Decimal("75")


def test_after_hours_tabs_are_in_the_small_hours(year):
    for r in (x for x in year if x.label == "after_hours"):
        assert re.search(r"\b(12|1|2):\d\d AM\b", r.raw_text)


# ---------------------------------------------------------------------------
# Seeding (two months, against the test database)
# ---------------------------------------------------------------------------

async def test_seed_creates_a_reviewed_business(db_session):
    admin = uuid.uuid4()
    uploaded = []

    async def _upload(path, data):
        uploaded.append(path)

    tenant = await seed_business(db_session, admin, months=2, now=NOW, upload=_upload)
    await db_session.commit()

    assert tenant.name.endswith(SUFFIX)
    members = dict((await db_session.execute(
        select(Membership.user_id, Membership.role).where(Membership.tenant_id == tenant.id))).all())
    assert members[admin] == "admin"
    assert all(members[employee_user_id(p.key)] == "member" for p in PEOPLE)
    employees = (await db_session.execute(select(Employee).where(Employee.tenant_id == tenant.id))).scalars().all()
    assert {e.name for e in employees} == {p.name for p in PEOPLE}
    assert (await db_session.execute(
        select(func.count()).select_from(PolicyRule).where(PolicyRule.tenant_id == tenant.id))).scalar_one() >= 6

    receipts = (await db_session.execute(select(Receipt).where(Receipt.tenant_id == tenant.id))).scalars().all()
    assert len(receipts) == len(generate(months=2, now=NOW)) == len(uploaded)
    assert all(r.ocr_method == "synthetic" and r.image_hash and r.employee_id for r in receipts)
    assert all(r.image_path.startswith(f"{tenant.id}/synthetic/") for r in receipts)
    statuses = Counter(r.status for r in receipts)
    assert statuses["approved"] > 0
    # Recent receipts wait for review
    recent = [r for r in receipts if r.created_at > NOW - timedelta(days=10)]
    assert recent and all(r.status in ("analyzed", "flagged") for r in recent)
    assert sum(r.category is not None for r in receipts) / len(receipts) > 0.9

    report = await evaluate(db_session, tenant.id)
    assert report.fraud.receipts == sum(n for label, n in Counter(
        r.items["synthetic"]["label"] for r in receipts).items() if label != "legit")
    assert report.by_label["resubmission"].caught == report.by_label["resubmission"].receipts
    assert "Detection on planted fraud" in format_report(report)


async def test_remove_deletes_the_business_and_its_files(db_session):
    tenant = await seed_business(db_session, uuid.uuid4(), months=1, now=NOW,
                                 upload=lambda path, data: _noop())
    await db_session.commit()
    deleted = []

    async def _delete(path):
        deleted.append(path)

    count = await remove_business(db_session, tenant.id, _delete)
    await db_session.commit()

    assert count == len(deleted) > 0
    assert await db_session.get(Tenant, tenant.id) is None
    for model in (Receipt, Employee, PolicyRule, Membership):
        left = await db_session.execute(select(func.count()).select_from(model).where(model.tenant_id == tenant.id))
        assert left.scalar_one() == 0


async def _noop():
    return None


async def test_remove_refuses_a_real_business(db_session):
    real = Tenant(name="AceCo", created_by_user_id=uuid.uuid4())
    db_session.add(real)
    await db_session.commit()
    with pytest.raises(SystemExit, match="isn't a synthetic business"):
        await remove_business(db_session, real.id)

    named = Tenant(name=f"Sneaky {SUFFIX}", created_by_user_id=uuid.uuid4())
    db_session.add(named)
    await db_session.flush()
    db_session.add(Receipt(tenant_id=named.id, submitted_by_user_id=uuid.uuid4(),
                           image_path="x.png", status="analyzed", ocr_method="paddle"))
    await db_session.commit()
    with pytest.raises(SystemExit, match="real receipts"):
        await remove_business(db_session, named.id)
