"""Create a synthetic business with a year of labelled receipts, or remove one.

Run from the backend/ directory:

    # Make yourself its admin by naming one of your businesses (or --admin-user-id)
    python seed_synthetic_business.py --admin-from-tenant 8
    python seed_synthetic_business.py --admin-from-tenant 8 --seed 7 --with-images
    python seed_synthetic_business.py --remove 14

The business gets seven employees (on the employee roster, with memberships),
the default policy rules, and about 480 receipts from synthetic/generator.py,
about 10% of them planted fraud. Receipts are inserted in submission order and
each goes through the real fraud pipeline as it would on upload, so flags and
scores are what the detectors actually produce. Receipts older than ten days
are then reviewed the way a manager would: flagged fraud mostly rejected,
missed fraud approved, most false alarms approved. Newer ones are left in the
review queue.

Each receipt's picture is drawn and hashed for duplicate detection; with
--with-images it's also uploaded to Storage so the receipt page can show it
(about 480 small PNGs). Without it, the receipt page says the image wasn't
found.

Labels are kept in each receipt's ``items["synthetic"]``; the run ends with
the detection report from synthetic/evaluate.py. Seeding takes a few minutes
against a hosted database: every receipt runs the whole pipeline.
"""

import argparse
import asyncio
import random
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.employee import Employee
from app.models.membership import Membership
from app.models.policy_rule import PolicyRule
from app.models.receipt import Receipt
from app.models.tenant import Tenant
from app.services.duplicate_detector import compute_image_hash
from app.services.fraud_detection_pipeline import run_fraud_pipeline
from app.services.fraud_scorer import is_shadow
from app.services.policy_defaults import build_default_rules
from synthetic.generator import PEOPLE, SyntheticReceipt, generate
from synthetic.render import render

SUFFIX = "(synthetic)"
DEFAULT_NAME = f"Lakeside Advisory Group {SUFFIX}"
REVIEW_AFTER = timedelta(days=10)

Upload = Callable[[str, bytes], Awaitable[None]]


def employee_user_id(key: str) -> uuid.UUID:
    """A stable user id for a synthetic employee (no Supabase account behind it)."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"receiptly-synthetic:{key}")


async def seed_business(
    db: AsyncSession,
    admin_user_id: uuid.UUID,
    *,
    seed: int = 2026,
    months: int = 12,
    name: str = DEFAULT_NAME,
    now: datetime | None = None,
    upload: Upload | None = None,
    progress: Callable[[str], None] = lambda msg: None,
) -> Tenant:
    """Create the business and its receipts in ``db`` (not committed)."""
    now = now or datetime.utcnow().replace(microsecond=0)
    if not name.endswith(SUFFIX):
        name = f"{name} {SUFFIX}"

    tenant = Tenant(name=name, created_by_user_id=admin_user_id)
    db.add(tenant)
    await db.flush()
    db.add(Membership(tenant_id=tenant.id, user_id=admin_user_id, role="admin"))
    db.add_all(build_default_rules(tenant.id))

    roster: dict[str, tuple[uuid.UUID, Employee]] = {}
    for person in PEOPLE:
        user_id = employee_user_id(person.key)
        employee = Employee(tenant_id=tenant.id, name=person.name, email=person.email,
                            department=person.department)
        db.add(employee)
        if user_id != admin_user_id:
            db.add(Membership(tenant_id=tenant.id, user_id=user_id, role="member"))
        roster[person.key] = (user_id, employee)
    await db.flush()

    receipts = generate(seed=seed, now=now, months=months)
    reviewer = random.Random(seed)
    progress(f"Business #{tenant.id} '{name}': {len(receipts)} receipts to analyze")

    with tempfile.TemporaryDirectory() as tmp:
        for n, synthetic in enumerate(receipts, 1):
            image = Path(tmp) / "receipt.png"
            render(synthetic.raw_text, synthetic.photo).save(image)
            if upload:
                image_path = f"{tenant.id}/synthetic/{uuid.uuid4().hex}.png"
                await upload(image_path, image.read_bytes())
            else:
                image_path = f"synthetic/{uuid.uuid4().hex}.png"  # never stored

            user_id, employee = roster[synthetic.person]
            receipt = Receipt(
                tenant_id=tenant.id,
                submitted_by_user_id=user_id,
                employee_id=employee.id,
                image_path=image_path,
                image_hash=compute_image_hash(str(image)),
                merchant=synthetic.merchant,
                amount=synthetic.amount,
                transaction_date=synthetic.transaction_date,
                items=_items(synthetic),
                ocr_confidence=Decimal("100"),
                ocr_method="synthetic",
                status="pending",
                created_at=synthetic.submitted_at,
                analyzed_at=synthetic.submitted_at,
            )
            db.add(receipt)
            await db.flush()
            flags = await run_fraud_pipeline(receipt, db)
            _review(receipt, synthetic, flags, now, reviewer)
            if n % 50 == 0 or n == len(receipts):
                await db.flush()
                progress(f"  {n}/{len(receipts)} analyzed")
    return tenant


def _items(synthetic: SyntheticReceipt) -> dict:
    return {
        "line_items": synthetic.line_items,
        "transaction_time": synthetic.transaction_time,
        "raw_text": synthetic.raw_text,
        "synthetic": {
            "label": synthetic.label,
            "scheme_group": synthetic.scheme_group,
            "kind": synthetic.kind,
        },
    }


def _review(receipt: Receipt, synthetic: SyntheticReceipt, flags, now: datetime, r: random.Random) -> None:
    """Decide older receipts the way a manager would; leave recent ones queued."""
    if receipt.created_at > now - REVIEW_AFTER:
        return
    scored = any(not is_shadow(f) for f in flags)
    fraud = synthetic.label != "legit"
    reject = scored and r.random() < (0.9 if fraud else 0.08)
    receipt.status = "rejected" if reject else "approved"
    receipt.reviewed_at = min(receipt.created_at + timedelta(hours=r.uniform(20, 96)), now)


async def remove_business(
    db: AsyncSession,
    tenant_id: int,
    delete_object: Callable[[str], Awaitable[None]] | None = None,
) -> int:
    """Delete a synthetic business and everything in it. Returns the receipt count.

    Refuses a business that isn't named as synthetic or holds any receipt that
    wasn't generated, so a real business can't be removed by mistake.
    """
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise SystemExit(f"No business with id {tenant_id}")
    if not tenant.name.endswith(SUFFIX):
        raise SystemExit(f"Business #{tenant_id} '{tenant.name}' isn't a synthetic business; not removing it")
    receipts = (await db.execute(select(Receipt).where(Receipt.tenant_id == tenant_id))).scalars().all()
    real = [r.id for r in receipts if r.ocr_method != "synthetic"]
    if real:
        raise SystemExit(f"Business #{tenant_id} has real receipts ({len(real)}); not removing it")

    if delete_object:
        for r in receipts:
            if r.image_path.startswith(f"{tenant_id}/synthetic/"):
                try:
                    await delete_object(r.image_path)
                except Exception as exc:  # noqa: BLE001 — leftover files are harmless
                    print(f"  could not delete {r.image_path}: {exc}", file=sys.stderr)

    await db.execute(delete(Receipt).where(Receipt.tenant_id == tenant_id))  # flags cascade
    await db.execute(delete(PolicyRule).where(PolicyRule.tenant_id == tenant_id))
    await db.execute(delete(Employee).where(Employee.tenant_id == tenant_id))
    await db.execute(delete(Tenant).where(Tenant.id == tenant_id))  # memberships, invitations cascade
    return len(receipts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create or remove a synthetic business.")
    who = parser.add_mutually_exclusive_group()
    who.add_argument("--admin-from-tenant", type=int, metavar="ID",
                     help="make the creator of this existing business the admin")
    who.add_argument("--admin-user-id", type=uuid.UUID, help="admin's Supabase user id")
    parser.add_argument("--seed", type=int, default=2026, help="same seed, same receipts (default 2026)")
    parser.add_argument("--months", type=int, default=12, help="months of history (default 12)")
    parser.add_argument("--name", default=DEFAULT_NAME, help="business name")
    parser.add_argument("--with-images", action="store_true", help="upload receipt pictures to Storage")
    parser.add_argument("--remove", type=int, metavar="ID", help="delete this synthetic business instead")
    args = parser.parse_args(argv)
    if args.remove is None and not (args.admin_from_tenant or args.admin_user_id):
        parser.error("say who the admin is: --admin-from-tenant ID or --admin-user-id UUID")
    return args


async def _main(args: argparse.Namespace) -> None:
    from app import supabase_client
    from app.database import async_session
    from synthetic.evaluate import evaluate, format_report

    async with async_session() as db:
        if args.remove is not None:
            count = await remove_business(db, args.remove, supabase_client.delete_object)
            await db.commit()
            print(f"Removed synthetic business #{args.remove} and its {count} receipts")
            return

        admin = args.admin_user_id
        if args.admin_from_tenant is not None:
            source = await db.get(Tenant, args.admin_from_tenant)
            if source is None:
                raise SystemExit(f"No business with id {args.admin_from_tenant}")
            admin = source.created_by_user_id

        async def _upload(path: str, data: bytes) -> None:
            await supabase_client.upload_object(path, data, "image/png")

        tenant = await seed_business(
            db, admin, seed=args.seed, months=args.months, name=args.name,
            upload=_upload if args.with_images else None, progress=print,
        )
        await db.commit()
        print(f"\nCreated business #{tenant.id}. Switch to it in the app to see the dashboard.\n")
        print(format_report(await evaluate(db, tenant.id)))


if __name__ == "__main__":
    asyncio.run(_main(parse_args()))
