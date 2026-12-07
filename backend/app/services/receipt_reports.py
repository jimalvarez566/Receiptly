"""Dashboard totals and CSV export.

Callers pass `filters`, the SQLAlchemy conditions that limit receipts to what
the requester may see.
"""
import csv
import io
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fraud_flag import FraudFlag
from app.models.receipt import Receipt
from app.schemas.receipt import ReceiptResponse
from app.services.fraud_scorer import is_shadow

STATUSES = ("pending", "flagged", "analyzed", "approved", "rejected")
RISK_LEVELS = ("low", "medium", "high")
FLAG_TYPES = ("duplicate", "policy_violation", "anomaly")
WEEKS = 12

CSV_HEADER = (
    "ID", "Uploaded (UTC)", "Transaction date", "Merchant", "Amount",
    "Category", "Status", "Score", "Risk level", "Flags",
)
# A spreadsheet treats a cell starting with one of these as a formula.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


async def _count_by(db: AsyncSession, column, keys: tuple, filters: list) -> dict:
    rows = await db.execute(select(column, func.count()).where(*filters).group_by(column))
    found = dict(rows.all())
    return {key: found.get(key, 0) for key in keys}


async def receipt_stats(db: AsyncSession, filters: list, today: date) -> dict:
    total = (await db.execute(select(func.count(Receipt.id)).where(*filters))).scalar_one()

    # Monday-to-Sunday weeks by upload date, oldest first, ending this week.
    this_monday = today - timedelta(days=today.weekday())
    first = this_monday - timedelta(weeks=WEEKS - 1)
    weeks = {first + timedelta(weeks=i): [0, 0.0] for i in range(WEEKS)}
    recent = await db.execute(
        select(Receipt.created_at, Receipt.amount).where(
            *filters, Receipt.created_at >= datetime.combine(first, datetime.min.time())
        )
    )
    for created_at, amount in recent.all():
        day = created_at.date()
        bucket = weeks.get(day - timedelta(days=day.weekday()))
        if bucket:
            bucket[0] += 1
            bucket[1] += float(amount or 0)

    flag_types = dict.fromkeys(FLAG_TYPES, 0)
    flags = await db.execute(
        select(FraudFlag).join(Receipt, FraudFlag.receipt_id == Receipt.id).where(*filters)
    )
    for flag in flags.scalars():
        # Shadow flags don't affect scores, so they aren't counted.
        if flag.flag_type in flag_types and not is_shadow(flag):
            flag_types[flag.flag_type] += 1

    return {
        "total": total,
        "by_status": await _count_by(db, Receipt.status, STATUSES, filters),
        "by_risk": await _count_by(db, Receipt.risk_level, RISK_LEVELS, filters),
        "weekly": [
            {"week_start": start.isoformat(), "count": count, "amount": round(amount, 2)}
            for start, (count, amount) in weeks.items()
        ],
        "flag_types": flag_types,
    }


def _text(value: str | None) -> str:
    if not value:
        return ""
    return "'" + value if value.startswith(_FORMULA_STARTS) else value


def receipts_to_csv(receipts: list[ReceiptResponse]) -> bytes:
    """CSV for already-redacted response models (see `present_receipts`)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_HEADER)
    for r in receipts:
        flags = "; ".join(
            ("[shadow] " if is_shadow(f) else "") + (f.description or f.flag_type)
            for f in sorted(r.fraud_flags, key=lambda f: f.id)
        )
        writer.writerow([
            r.id,
            r.created_at.strftime("%Y-%m-%d %H:%M"),
            r.transaction_date.isoformat() if r.transaction_date else "",
            _text(r.merchant),
            f"{r.amount:.2f}" if r.amount is not None else "",
            _text(r.category),
            _text(r.status),
            r.fraud_score if r.fraud_score is not None else "",
            r.risk_level or "",
            _text(flags),
        ])
    # The byte-order mark makes Excel read the file as UTF-8.
    return out.getvalue().encode("utf-8-sig")
