"""Dashboard stats and CSV export."""
import csv
import io
import uuid
from datetime import date, datetime, timedelta

import pytest

from app import supabase_client
from app.api.v1 import receipts as receipts_module
from app.models import Membership, Receipt, Tenant
from app.models.employee import Employee
from app.models.fraud_flag import FraudFlag
from tests.conftest import make_token

STATS = "/api/v1/receipts/stats"
EXPORT = "/api/v1/receipts/export"


def _h(user_id, tenant_id):
    return {"Authorization": f"Bearer {make_token(user_id)}", "X-Tenant-ID": str(tenant_id)}


async def _team(db, admin_id, member_id, name="AceCo"):
    tenant = Tenant(name=name, created_by_user_id=uuid.UUID(admin_id))
    db.add(tenant)
    await db.flush()
    db.add(Membership(tenant_id=tenant.id, user_id=uuid.UUID(admin_id), role="admin"))
    db.add(Membership(tenant_id=tenant.id, user_id=uuid.UUID(member_id), role="member"))
    await db.commit()
    return tenant


async def _receipt(db, tenant, user_id, **fields):
    fields.setdefault("status", "analyzed")
    r = Receipt(image_path="x.png", tenant_id=tenant.id,
                submitted_by_user_id=uuid.UUID(user_id), **fields)
    db.add(r)
    await db.commit()
    return r


async def _flag(db, receipt, flag_type="policy_violation", description="over limit", details=None):
    db.add(FraudFlag(receipt_id=receipt.id, flag_type=flag_type, severity="high",
                     description=description, details=details, confidence_score=100))
    await db.commit()


def _rows(resp):
    return list(csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig"))))


async def test_stats_empty_business(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()
    assert body["total"] == 0
    assert body["by_status"] == {"pending": 0, "flagged": 0, "analyzed": 0, "approved": 0, "rejected": 0}
    assert body["by_risk"] == {"low": 0, "medium": 0, "high": 0}
    assert body["flag_types"] == {"duplicate": 0, "policy_violation": 0, "anomaly": 0}
    assert body["range"] == "all"
    assert body["spend"]["bucket"] == "day"
    assert body["spend"]["points"] == [{"start": datetime.utcnow().date().isoformat(), "total": 0, "flagged": 0, "count": 0}]
    assert body["summary"] == {"total": 0, "flagged": 0, "count": 0, "flagged_count": 0}
    assert body["by_category"] == [] and body["employees"] == []


def _months_ago(today: date, n: int) -> date:
    month = today.month - n
    return date(today.year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


async def test_twelve_months_of_spend_by_month(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    today = datetime.utcnow().date()
    this_month, three_ago = _months_ago(today, 0), _months_ago(today, 3)
    await _receipt(db_session, t, user_a_id, amount=40, transaction_date=this_month, fraud_score=55)
    await _receipt(db_session, t, user_a_id, amount=10, transaction_date=this_month)
    await _receipt(db_session, t, user_b_id, amount=25.5, transaction_date=three_ago)
    # No transaction date read: counted on its upload date
    await _receipt(db_session, t, user_b_id, amount=5, created_at=datetime.utcnow())
    # Outside the range: in the totals, not in the charts
    await _receipt(db_session, t, user_b_id, amount=999, transaction_date=today - timedelta(days=500))

    body = (await client.get(STATS, params={"range": "12m"}, headers=_h(user_a_id, t.id))).json()

    assert body["total"] == 5
    assert body["spend"]["bucket"] == "month"
    points = body["spend"]["points"]
    assert len(points) == 12
    assert points[0]["start"] == _months_ago(today, 11).isoformat()
    assert points[-1] == {"start": this_month.isoformat(), "total": 55, "flagged": 40, "count": 3}
    assert points[-4] == {"start": three_ago.isoformat(), "total": 25.5, "flagged": 0, "count": 1}
    assert body["summary"] == {"total": 80.5, "flagged": 40, "count": 4, "flagged_count": 1}


@pytest.mark.parametrize("range_key, bucket, first", [
    ("30d", "day", lambda d: d - timedelta(days=29)),
    ("90d", "week", lambda d: (d - timedelta(days=89)) - timedelta(days=(d - timedelta(days=89)).weekday())),
])
async def test_short_ranges_use_days_and_weeks(client, db_session, user_a_id, user_b_id, range_key, bucket, first):
    t = await _team(db_session, user_a_id, user_b_id)
    today = datetime.utcnow().date()
    body = (await client.get(STATS, params={"range": range_key}, headers=_h(user_a_id, t.id))).json()
    assert body["spend"]["bucket"] == bucket
    assert body["spend"]["points"][0]["start"] == first(today).isoformat()


async def test_all_time_sizes_buckets_to_the_data(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    today = datetime.utcnow().date()
    await _receipt(db_session, t, user_a_id, amount=3, transaction_date=today - timedelta(days=2))
    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()
    assert body["spend"]["bucket"] == "day"
    assert [p["start"] for p in body["spend"]["points"]] == [
        (today - timedelta(days=n)).isoformat() for n in (2, 1, 0)
    ]


async def test_unknown_range_is_rejected(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    resp = await client.get(STATS, params={"range": "5y"}, headers=_h(user_a_id, t.id))
    assert resp.status_code == 422


async def test_spend_by_category_largest_first_uncategorized_last(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    today = datetime.utcnow().date()
    for category, amount in [("meals", 20), ("travel", 300), (None, 500), ("meals", 15)]:
        await _receipt(db_session, t, user_a_id, amount=amount, category=category, transaction_date=today)
    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()
    assert body["by_category"] == [
        {"category": "travel", "total": 300, "count": 1},
        {"category": "meals", "total": 35, "count": 2},
        {"category": None, "total": 500, "count": 1},
    ]


async def test_flag_types_follow_the_range(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    today = datetime.utcnow().date()
    recent = await _receipt(db_session, t, user_a_id, amount=1, transaction_date=today)
    old = await _receipt(db_session, t, user_a_id, amount=1, transaction_date=today - timedelta(days=200))
    await _flag(db_session, recent, "duplicate")
    await _flag(db_session, recent, "anomaly", details={"shadow": True})
    await _flag(db_session, old, "policy_violation")

    last_30 = (await client.get(STATS, params={"range": "30d"}, headers=_h(user_a_id, t.id))).json()
    everything = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()
    assert last_30["flag_types"] == {"duplicate": 1, "policy_violation": 0, "anomaly": 0}
    assert everything["flag_types"] == {"duplicate": 1, "policy_violation": 1, "anomaly": 0}


async def test_employees_table_for_admins(client, db_session, user_a_id, user_b_id, user_c_id, monkeypatch):
    t = await _team(db_session, user_a_id, user_b_id)
    db_session.add(Membership(tenant_id=t.id, user_id=uuid.UUID(user_c_id), role="member"))
    pat = Employee(tenant_id=t.id, name="Pat Reyes", email="pat@example.com", department="Sales")
    db_session.add(pat)
    await db_session.commit()
    today = datetime.utcnow().date()
    # Admin (you), a member with an account, and a roster employee
    await _receipt(db_session, t, user_a_id, amount=10, transaction_date=today)
    await _receipt(db_session, t, user_b_id, amount=50, transaction_date=today - timedelta(days=3),
                   fraud_score=40, status="rejected")
    await _receipt(db_session, t, user_b_id, amount=30, transaction_date=today)
    await _receipt(db_session, t, user_c_id, amount=200, transaction_date=today, employee_id=pat.id)

    looked_up = []

    async def _email(user_id):
        looked_up.append(str(user_id))
        return "member@example.com"

    monkeypatch.setattr(supabase_client, "get_user_email", _email)
    receipts_module._EMAIL_CACHE.clear()

    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()

    assert body["employees"] == [
        {"user_id": user_c_id, "name": "Pat Reyes", "department": "Sales", "receipts": 1,
         "total": 200, "flagged": 0, "rejected": 0, "last_date": today.isoformat()},
        {"user_id": user_b_id, "name": "member@example.com", "department": None, "receipts": 2,
         "total": 80, "flagged": 1, "rejected": 1, "last_date": today.isoformat()},
        {"user_id": user_a_id, "name": "user@example.com", "department": None, "receipts": 1,
         "total": 10, "flagged": 0, "rejected": 0, "last_date": today.isoformat()},
    ]
    assert looked_up == [user_b_id]  # roster names and the caller need no lookup


async def test_employee_lookup_failure_leaves_name_empty(client, db_session, user_a_id, user_b_id, monkeypatch):
    t = await _team(db_session, user_a_id, user_b_id)
    await _receipt(db_session, t, user_b_id, amount=5, transaction_date=datetime.utcnow().date())

    async def _down(user_id):
        raise RuntimeError("auth down")

    monkeypatch.setattr(supabase_client, "get_user_email", _down)
    receipts_module._EMAIL_CACHE.clear()

    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()
    assert body["employees"][0]["name"] is None


async def test_members_get_no_employees_table(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    await _receipt(db_session, t, user_b_id, amount=5, transaction_date=datetime.utcnow().date())
    body = (await client.get(STATS, headers=_h(user_b_id, t.id))).json()
    assert body["employees"] is None


async def test_member_stats_and_export_are_own_only(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    mine = await _receipt(db_session, t, user_b_id)
    theirs = await _receipt(db_session, t, user_a_id)
    await _flag(db_session, theirs, "duplicate")

    stats = (await client.get(STATS, headers=_h(user_b_id, t.id))).json()
    rows = _rows(await client.get(EXPORT, headers=_h(user_b_id, t.id)))

    assert stats["total"] == 1 and stats["flag_types"]["duplicate"] == 0
    assert [row["ID"] for row in rows] == [str(mine.id)]


async def test_other_business_is_never_included(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    other = await _team(db_session, user_a_id, user_b_id, name="OtherCo")
    await _receipt(db_session, other, user_a_id)

    assert (await client.get(STATS, headers=_h(user_a_id, t.id))).json()["total"] == 0
    assert _rows(await client.get(EXPORT, headers=_h(user_a_id, t.id))) == []


async def test_non_member_is_refused(client, db_session, user_a_id, user_b_id, user_c_id):
    t = await _team(db_session, user_a_id, user_b_id)
    for url in (STATS, EXPORT):
        assert (await client.get(url, headers=_h(user_c_id, t.id))).status_code == 403


async def test_export_content_filter_and_headers(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    name = 'Café "Zoë", Inc.\nSecond line'
    r = await _receipt(db_session, t, user_a_id, status="flagged", merchant=name, amount=12.5,
                       transaction_date=date(2026, 12, 1), fraud_score=75, risk_level="high")
    await _receipt(db_session, t, user_a_id)
    await _flag(db_session, r, description="over limit")
    await _flag(db_session, r, "anomaly", description="unusual week", details={"shadow": True})

    resp = await client.get(EXPORT + "?status=flagged", headers=_h(user_a_id, t.id))

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    [row] = _rows(resp)
    assert row["Merchant"] == name
    assert row["Amount"] == "12.50"
    assert row["Transaction date"] == "2026-12-01"
    assert (row["Score"], row["Risk level"], row["Status"]) == ("75", "high", "flagged")
    assert row["Flags"] == "over limit; [shadow] unusual week"


async def test_export_blank_fields(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    await _receipt(db_session, t, user_a_id)
    [row] = _rows(await client.get(EXPORT, headers=_h(user_a_id, t.id)))
    for column in ("Transaction date", "Merchant", "Amount", "Category", "Score", "Flags"):
        assert row[column] == ""


async def test_export_neutralises_spreadsheet_formulas(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    starts = ["=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx"]
    for value in starts:
        await _receipt(db_session, t, user_a_id, merchant=value, category=value)
    rows = _rows(await client.get(EXPORT, headers=_h(user_a_id, t.id)))
    assert sorted(r["Merchant"] for r in rows) == sorted("'" + s for s in starts)
    assert sorted(r["Category"] for r in rows) == sorted("'" + s for s in starts)


async def test_member_export_hides_colleague_receipt_numbers(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    theirs = await _receipt(db_session, t, user_a_id)
    mine = await _receipt(db_session, t, user_b_id)
    await _flag(db_session, mine, "duplicate",
                description=f"Image matches receipt #{theirs.id}.",
                details={"duplicate_receipt_id": theirs.id})

    [row] = _rows(await client.get(EXPORT, headers=_h(user_b_id, t.id)))

    assert row["Flags"] == "Image matches another receipt in your business."
