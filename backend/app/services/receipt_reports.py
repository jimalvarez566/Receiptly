"""Dashboard totals and CSV export.

Callers pass `filters`, the SQLAlchemy conditions that limit receipts to what
the requester may see.
"""
import csv
import io
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.employee import Employee
from app.models.fraud_flag import FraudFlag
from app.models.receipt import Receipt
from app.schemas.receipt import ReceiptResponse
from app.services.fraud_scorer import is_shadow

STATUSES = ("pending", "flagged", "analyzed", "approved", "rejected")
RISK_LEVELS = ("low", "medium", "high")
FLAG_TYPES = ("duplicate", "policy_violation", "anomaly")

# Date-range presets: days back from today, or None for everything.
RANGES: dict[str, int | None] = {"30d": 30, "90d": 90, "12m": 365, "all": None}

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


# ---------------------------------------------------------------------------
# Time buckets
# ---------------------------------------------------------------------------

def _bucket_size(days: int) -> str:
    """Days for a month or less, weeks up to about four months, then months."""
    if days <= 31:
        return "day"
    if days <= 120:
        return "week"
    return "month"


def _bucket_start(day: date, size: str) -> date:
    if size == "week":
        return day - timedelta(days=day.weekday())  # Monday
    if size == "month":
        return day.replace(day=1)
    return day


def _next_bucket(start: date, size: str) -> date:
    if size == "day":
        return start + timedelta(days=1)
    if size == "week":
        return start + timedelta(weeks=1)
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1)


def _window(range_key: str, today: date, first_day: date | None) -> tuple[date, str]:
    """(first day of the window, bucket size). The window ends today.

    Presets start on a bucket boundary, so the first bucket is whole: "12m"
    is the current month and the eleven before it. "all" starts at the
    earliest receipt and sizes buckets by how long ago that was.
    """
    days = RANGES[range_key]
    if days is None:
        start = min(first_day or today, today)
        size = _bucket_size((today - start).days + 1)
    else:
        start = today - timedelta(days=days - 1)
        size = _bucket_size(days)
    if size == "month" and days is not None:
        month = today.month - 11
        start = date(today.year + (month - 1) // 12, (month - 1) % 12 + 1, 1)
    return _bucket_start(start, size), size


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

async def receipt_stats(
    db: AsyncSession,
    filters: list,
    today: date,
    range_key: str = "all",
    include_employees: bool = False,
) -> dict:
    """Dashboard numbers over the receipts matching ``filters``.

    ``total``, ``by_status`` and ``by_risk`` describe the receipts as they
    stand now (the review queue), whatever the range. Everything else covers
    receipts whose spend date falls in the range: the transaction date, or
    the upload date when OCR read none. "Flagged" means at least one scored
    fraud flag (fraud_score > 0); shadow flags don't count.

    ``employees`` (per submitter) is only filled in when ``include_employees``;
    names come from the employee roster where receipts are linked to it, and
    are otherwise left for the caller to resolve.
    """
    total = (await db.execute(select(func.count(Receipt.id)).where(*filters))).scalar_one()

    spend_day = func.coalesce(Receipt.transaction_date, cast(Receipt.created_at, Date))
    first_day = (await db.execute(select(func.min(spend_day)).where(*filters))).scalar_one()
    start, size = _window(range_key, today, first_day)

    rows = (await db.execute(
        select(
            Receipt.id, spend_day, Receipt.amount, Receipt.fraud_score, Receipt.category,
            Receipt.status, Receipt.submitted_by_user_id, Receipt.employee_id,
        ).where(*filters, spend_day >= start, spend_day <= today)
    )).all()

    # Spend over time
    buckets: dict[date, dict] = {}
    cursor = start
    while cursor <= today:
        buckets[cursor] = {"start": cursor.isoformat(), "total": 0.0, "flagged": 0.0, "count": 0}
        cursor = _next_bucket(cursor, size)

    by_category: dict[str | None, dict] = {}
    people: dict = {}
    summary = {"total": 0.0, "flagged": 0.0, "count": 0, "flagged_count": 0}

    for _id, day, amount, score, category, status, submitter, employee_id in rows:
        value = float(amount or 0)
        flagged = (score or 0) > 0

        point = buckets[_bucket_start(day, size)]
        point["count"] += 1
        point["total"] += value
        summary["count"] += 1
        summary["total"] += value
        if flagged:
            point["flagged"] += value
            summary["flagged"] += value
            summary["flagged_count"] += 1

        cat = by_category.setdefault(category, {"category": category, "total": 0.0, "count": 0})
        cat["total"] += value
        cat["count"] += 1

        if include_employees:
            person = people.setdefault(submitter, {
                "user_id": str(submitter), "receipts": 0, "total": 0.0, "flagged": 0,
                "rejected": 0, "last_date": None, "_employee_ids": Counter(),
            })
            person["receipts"] += 1
            person["total"] += value
            person["flagged"] += flagged
            person["rejected"] += status == "rejected"
            person["last_date"] = max(person["last_date"] or day, day)
            if employee_id is not None:
                person["_employee_ids"][employee_id] += 1

    flag_types = dict.fromkeys(FLAG_TYPES, 0)
    ids = [r[0] for r in rows]
    if ids:
        flags = await db.execute(select(FraudFlag).where(FraudFlag.receipt_id.in_(ids)))
        for flag in flags.scalars():
            # Shadow flags don't affect scores, so they aren't counted.
            if flag.flag_type in flag_types and not is_shadow(flag):
                flag_types[flag.flag_type] += 1

    return {
        "total": total,
        "by_status": await _count_by(db, Receipt.status, STATUSES, filters),
        "by_risk": await _count_by(db, Receipt.risk_level, RISK_LEVELS, filters),
        "range": range_key,
        "start": start.isoformat(),
        "end": today.isoformat(),
        "summary": _rounded(summary),
        "spend": {"bucket": size, "points": [_rounded(p) for p in buckets.values()]},
        # Largest first; uncategorized last
        "by_category": [
            _rounded(c) for c in sorted(
                by_category.values(), key=lambda c: (c["category"] is None, -c["total"])
            )
        ],
        "flag_types": flag_types,
        "employees": await _employees(db, people) if include_employees else None,
    }


async def _employees(db: AsyncSession, people: dict) -> list[dict]:
    """Per-submitter rows, biggest spenders first, named from the roster when linked."""
    roster_ids = {p["_employee_ids"].most_common(1)[0][0] for p in people.values() if p["_employee_ids"]}
    roster = {}
    if roster_ids:
        found = await db.execute(select(Employee).where(Employee.id.in_(roster_ids)))
        roster = {e.id: e for e in found.scalars()}

    out = []
    for person in people.values():
        counts = person.pop("_employee_ids")
        employee = roster.get(counts.most_common(1)[0][0]) if counts else None
        person["name"] = employee.name if employee else None
        person["department"] = employee.department if employee else None
        person["last_date"] = person["last_date"].isoformat() if person["last_date"] else None
        out.append(_rounded(person))
    return sorted(out, key=lambda p: -p["total"])


def _rounded(d: dict) -> dict:
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in d.items()}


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
