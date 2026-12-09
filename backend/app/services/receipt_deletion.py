"""Deleting a receipt, and clearing the flags on other receipts that point at it."""

import logging

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.fraud_flag import RECEIPT_REFERENCE_KEYS, FraudFlag
from app.models.receipt import Receipt
from app.services.fraud_scorer import calculate_score, is_shadow

logger = logging.getLogger(__name__)

# Receipts whose score still reflects a live assessment. Approved and rejected
# receipts keep their flags: they are the record of what the reviewer saw.
_RESCORED_STATUSES = ("analyzed", "flagged")


async def remove_receipt(receipt: Receipt, db: AsyncSession) -> list[int]:
    """Delete ``receipt`` and its flags, and rescore receipts flagged because of it.

    A duplicate, short-window-duplicate or content-match flag says "this
    matches receipt #N". Once #N is deleted that flag is stale: after an
    accidental double upload, deleting the first copy would otherwise leave
    the second flagged as a duplicate of a receipt that no longer exists. So
    the business's unreviewed receipts lose the flags that point at the
    deleted receipt, and their score, risk level and status are recomputed
    from the flags that remain (their cached explanation is cleared).

    Returns the ids of the rescored receipts. Doesn't touch Storage.
    """
    deleted_id = receipt.id
    points_at_it = or_(
        *(FraudFlag.details[key].astext == str(deleted_id) for key in RECEIPT_REFERENCE_KEYS)
    )
    result = await db.execute(
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(Receipt.tenant_id == receipt.tenant_id)
        .where(Receipt.id != deleted_id)
        .where(Receipt.status.in_(_RESCORED_STATUSES))
        .where(Receipt.id.in_(select(FraudFlag.receipt_id).where(points_at_it)))
    )
    affected = list(result.scalars().all())

    await db.delete(receipt)  # its own flags are deleted with it

    for other in affected:
        # Removing a flag from the collection deletes it (delete-orphan cascade)
        other.fraud_flags = [f for f in other.fraud_flags if not _points_at(f, deleted_id)]
        other.fraud_score, other.risk_level = calculate_score(other.fraud_flags)
        other.status = "flagged" if any(not is_shadow(f) for f in other.fraud_flags) else "analyzed"
        other.explanation = None

    await db.flush()
    if affected:
        logger.info(
            "Deleting receipt %d cleared flags on receipt(s) %s",
            deleted_id, ", ".join(str(r.id) for r in affected),
        )
    return [r.id for r in affected]


def _points_at(flag: FraudFlag, receipt_id: int) -> bool:
    details = flag.details if isinstance(flag.details, dict) else {}
    return any(str(details.get(key)) == str(receipt_id) for key in RECEIPT_REFERENCE_KEYS)
