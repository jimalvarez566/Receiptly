"""Dashboard stats and CSV export."""
import csv
import io
import uuid
from datetime import date, datetime, timedelta

from app.models import Membership, Receipt, Tenant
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
    assert len(body["weekly"]) == 12
    assert all(w["count"] == 0 and w["amount"] == 0 for w in body["weekly"])


async def test_stats_counts_and_weekly_buckets(client, db_session, user_a_id, user_b_id):
    t = await _team(db_session, user_a_id, user_b_id)
    now = datetime.utcnow()
    r = await _receipt(db_session, t, user_a_id, status="flagged", risk_level="high",
                       amount=10, created_at=now)
    await _receipt(db_session, t, user_b_id, amount=None, created_at=now)
    await _receipt(db_session, t, user_b_id, amount=99, created_at=now - timedelta(weeks=20))
    await _flag(db_session, r, "duplicate")
    await _flag(db_session, r, "anomaly", details={"shadow": True})

    body = (await client.get(STATS, headers=_h(user_a_id, t.id))).json()

    assert body["total"] == 3
    assert body["by_status"]["flagged"] == 1 and body["by_status"]["analyzed"] == 2
    assert body["by_risk"]["high"] == 1
    assert body["flag_types"] == {"duplicate": 1, "policy_violation": 0, "anomaly": 0}
    monday = now.date() - timedelta(days=now.weekday())
    assert body["weekly"][-1] == {"week_start": monday.isoformat(), "count": 2, "amount": 10}
    assert body["weekly"][0]["week_start"] == (monday - timedelta(weeks=11)).isoformat()
    assert sum(w["count"] for w in body["weekly"]) == 2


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
