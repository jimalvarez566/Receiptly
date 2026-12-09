"""DELETE /api/v1/receipts/{id}: who may delete, file cleanup, and stale flags."""
import uuid

import pytest
from sqlalchemy import select

from app import supabase_client
from app.models import Membership, Receipt, Tenant
from app.models.fraud_flag import FraudFlag
from tests.conftest import make_token


@pytest.fixture
def deleted_files(monkeypatch):
    """Record Storage deletes instead of making them."""
    paths: list[str] = []

    async def _delete(path):
        paths.append(path)

    monkeypatch.setattr(supabase_client, "delete_object", _delete)
    return paths


def _h(user_id, tenant_id):
    return {"Authorization": f"Bearer {make_token(user_id)}", "X-Tenant-ID": str(tenant_id)}


async def _seed_team(db_session, admin_id, member_id, name="AceCo"):
    tenant = Tenant(name=name, created_by_user_id=uuid.UUID(admin_id))
    db_session.add(tenant)
    await db_session.flush()
    db_session.add(Membership(tenant_id=tenant.id, user_id=uuid.UUID(admin_id), role="admin"))
    db_session.add(Membership(tenant_id=tenant.id, user_id=uuid.UUID(member_id), role="member"))
    await db_session.commit()
    return tenant


async def _receipt(db_session, tenant, user_id, status="analyzed", **kw):
    r = Receipt(
        image_path=f"{tenant.id}/{uuid.uuid4().hex}.png", tenant_id=tenant.id,
        submitted_by_user_id=uuid.UUID(user_id), status=status, **kw,
    )
    db_session.add(r)
    await db_session.commit()
    return r


async def _exists(db_session, receipt_id) -> bool:
    db_session.expire_all()
    found = await db_session.execute(select(Receipt.id).where(Receipt.id == receipt_id))
    return found.scalar_one_or_none() is not None


# ---------------------------------------------------------------------------
# Who may delete
# ---------------------------------------------------------------------------

async def test_member_deletes_own_receipt(client, db_session, user_a_id, user_b_id, deleted_files):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    r = await _receipt(db_session, t, user_b_id, status="flagged")

    resp = await client.delete(f"/api/v1/receipts/{r.id}", headers=_h(user_b_id, t.id))

    assert resp.status_code == 204
    assert not await _exists(db_session, r.id)
    assert deleted_files == [r.image_path]


async def test_member_cannot_delete_colleagues_receipt(
    client, db_session, user_a_id, user_b_id, user_c_id, deleted_files
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    db_session.add(Membership(tenant_id=t.id, user_id=uuid.UUID(user_c_id), role="member"))
    await db_session.commit()
    theirs = await _receipt(db_session, t, user_c_id)

    resp = await client.delete(f"/api/v1/receipts/{theirs.id}", headers=_h(user_b_id, t.id))

    assert resp.status_code == 403
    assert await _exists(db_session, theirs.id)
    assert deleted_files == []


@pytest.mark.parametrize("status", ["approved", "rejected"])
async def test_member_cannot_delete_own_reviewed_receipt(
    client, db_session, user_a_id, user_b_id, deleted_files, status
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    r = await _receipt(db_session, t, user_b_id, status=status)

    resp = await client.delete(f"/api/v1/receipts/{r.id}", headers=_h(user_b_id, t.id))

    assert resp.status_code == 403
    assert resp.json()["detail"] == f"This receipt has been {status}, so only an admin can delete it"
    assert await _exists(db_session, r.id)


@pytest.mark.parametrize("status", ["pending", "analyzed", "flagged", "approved", "rejected"])
async def test_admin_deletes_any_receipt_in_business(
    client, db_session, user_a_id, user_b_id, deleted_files, status
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    members = await _receipt(db_session, t, user_b_id, status=status)

    resp = await client.delete(f"/api/v1/receipts/{members.id}", headers=_h(user_a_id, t.id))

    assert resp.status_code == 204
    assert not await _exists(db_session, members.id)


async def test_admin_cannot_delete_another_business_receipt(
    client, db_session, user_a_id, user_b_id, user_c_id, deleted_files
):
    ace = await _seed_team(db_session, user_a_id, user_b_id, "AceCo")
    bee = await _seed_team(db_session, user_c_id, user_b_id, "BeeCo")
    bees = await _receipt(db_session, bee, user_c_id)

    resp = await client.delete(f"/api/v1/receipts/{bees.id}", headers=_h(user_a_id, ace.id))

    assert resp.status_code == 404
    assert await _exists(db_session, bees.id)


async def test_missing_receipt_is_404(client, db_session, user_a_id, user_b_id, deleted_files):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    resp = await client.delete("/api/v1/receipts/999999", headers=_h(user_a_id, t.id))
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Flags and files
# ---------------------------------------------------------------------------

async def test_deleting_removes_the_receipts_own_flags(
    client, db_session, user_a_id, user_b_id, deleted_files
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    r = await _receipt(db_session, t, user_b_id, status="flagged")
    db_session.add(FraudFlag(receipt_id=r.id, flag_type="policy_violation", severity="low",
                             details={}, confidence_score=70))
    await db_session.commit()

    await client.delete(f"/api/v1/receipts/{r.id}", headers=_h(user_b_id, t.id))

    flags = await db_session.execute(select(FraudFlag.id).where(FraudFlag.receipt_id == r.id))
    assert flags.all() == []


async def test_storage_failure_still_deletes_receipt(
    client, db_session, user_a_id, user_b_id, monkeypatch
):
    async def _fail(path):
        raise RuntimeError("Storage delete failed: 500")

    monkeypatch.setattr(supabase_client, "delete_object", _fail)
    t = await _seed_team(db_session, user_a_id, user_b_id)
    r = await _receipt(db_session, t, user_b_id)

    resp = await client.delete(f"/api/v1/receipts/{r.id}", headers=_h(user_b_id, t.id))

    assert resp.status_code == 204
    assert not await _exists(db_session, r.id)


async def test_deleting_the_first_of_a_double_upload_clears_the_seconds_flag(
    client, db_session, user_a_id, user_b_id, deleted_files
):
    """Uploaded twice by mistake, and the first copy deleted: the second isn't a duplicate."""
    t = await _seed_team(db_session, user_a_id, user_b_id)
    first = await _receipt(db_session, t, user_b_id)
    second = await _receipt(db_session, t, user_b_id, status="flagged", fraud_score=80,
                            risk_level="high", explanation="Looks like a duplicate.")
    db_session.add_all([
        FraudFlag(receipt_id=second.id, flag_type="duplicate", severity="high",
                  details={"duplicate_receipt_id": first.id, "hash_distance": 2},
                  confidence_score=97),
        FraudFlag(receipt_id=second.id, flag_type="anomaly", severity="high",
                  details={"signal": "content_match", "matching_receipt_id": first.id,
                           "shadow": True},
                  confidence_score=90),
        FraudFlag(receipt_id=second.id, flag_type="policy_violation", severity="low",
                  details={"rule_name": "Round number detection"}, confidence_score=70),
    ])
    await db_session.commit()

    second_id, headers = second.id, _h(user_b_id, t.id)
    resp = await client.delete(f"/api/v1/receipts/{first.id}", headers=headers)
    assert resp.status_code == 204

    db_session.expire_all()
    got = (await client.get(f"/api/v1/receipts/{second_id}", headers=headers)).json()
    assert [f["flag_type"] for f in got["fraud_flags"]] == ["policy_violation"]
    assert got["status"] == "flagged"  # the round-number flag still scores
    assert got["risk_level"] == "low"
    assert got["fraud_score"] < 80
    assert got["explanation"] is None


async def test_receipt_with_only_stale_flags_becomes_analyzed(
    client, db_session, user_a_id, user_b_id, deleted_files
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    first = await _receipt(db_session, t, user_b_id)
    second = await _receipt(db_session, t, user_b_id, status="flagged", fraud_score=80,
                            risk_level="high")
    db_session.add(FraudFlag(receipt_id=second.id, flag_type="duplicate", severity="high",
                             details={"duplicate_receipt_id": first.id}, confidence_score=97))
    await db_session.commit()

    second_id = second.id
    await client.delete(f"/api/v1/receipts/{first.id}", headers=_h(user_a_id, t.id))

    db_session.expire_all()
    got = await db_session.get(Receipt, second_id)
    assert got.status == "analyzed"
    assert got.fraud_score == 0
    assert got.risk_level == "low"


async def test_reviewed_receipts_keep_flags_pointing_at_a_deleted_receipt(
    client, db_session, user_a_id, user_b_id, deleted_files
):
    """A rejected receipt's flags are the record of why it was rejected."""
    t = await _seed_team(db_session, user_a_id, user_b_id)
    first = await _receipt(db_session, t, user_b_id)
    rejected = await _receipt(db_session, t, user_b_id, status="rejected", fraud_score=80,
                              risk_level="high")
    db_session.add(FraudFlag(receipt_id=rejected.id, flag_type="duplicate", severity="high",
                             details={"duplicate_receipt_id": first.id}, confidence_score=97))
    await db_session.commit()

    rejected_id = rejected.id
    await client.delete(f"/api/v1/receipts/{first.id}", headers=_h(user_a_id, t.id))

    db_session.expire_all()
    got = await db_session.get(Receipt, rejected_id)
    flags = await db_session.execute(select(FraudFlag).where(FraudFlag.receipt_id == rejected_id))
    assert len(flags.all()) == 1
    assert (got.status, got.fraud_score) == ("rejected", 80)


async def test_flags_pointing_at_other_receipts_are_untouched(
    client, db_session, user_a_id, user_b_id, deleted_files
):
    t = await _seed_team(db_session, user_a_id, user_b_id)
    keep = await _receipt(db_session, t, user_b_id)
    gone = await _receipt(db_session, t, user_b_id)
    dup = await _receipt(db_session, t, user_b_id, status="flagged", fraud_score=80,
                         risk_level="high")
    db_session.add(FraudFlag(receipt_id=dup.id, flag_type="duplicate", severity="high",
                             details={"duplicate_receipt_id": keep.id}, confidence_score=97))
    await db_session.commit()

    dup_id = dup.id
    await client.delete(f"/api/v1/receipts/{gone.id}", headers=_h(user_a_id, t.id))

    db_session.expire_all()
    got = await db_session.get(Receipt, dup_id)
    assert (got.status, got.fraud_score) == ("flagged", 80)
