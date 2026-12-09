"""How well the fraud detectors do on a synthetic business's labelled receipts.

    python -m synthetic.evaluate --tenant-id 12

A receipt counts as caught when it has at least one scored flag, the thing
that puts it in front of a reviewer. Shadow-mode signals are reported
separately: they're recorded but don't score yet.

This is the yardstick for any new detector, Isolation Forest included: seed a
business, run this, add the detector, re-analyze, run it again. Same seed,
same receipts, so the numbers are comparable.
"""

import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.fraud_flag import FraudFlag
from app.models.receipt import Receipt
from app.services.fraud_scorer import is_shadow
from synthetic.generator import SCHEMES


@dataclass
class Tally:
    receipts: int = 0
    caught: int = 0
    shadow_only: int = 0
    detectors: Counter = field(default_factory=Counter)   # scored flags by detector
    shadow: Counter = field(default_factory=Counter)      # shadow flags by detector


@dataclass
class Report:
    by_label: dict[str, Tally]                            # "legit" or a scheme

    @property
    def fraud(self) -> Tally:
        total = Tally()
        for label, t in self.by_label.items():
            if label != "legit":
                total.receipts += t.receipts
                total.caught += t.caught
                total.shadow_only += t.shadow_only
                total.detectors.update(t.detectors)
        return total

    @property
    def legit(self) -> Tally:
        return self.by_label.get("legit", Tally())

    def rates(self) -> dict[str, float | None]:
        tp, fn = self.fraud.caught, self.fraud.receipts - self.fraud.caught
        fp, tn = self.legit.caught, self.legit.receipts - self.legit.caught
        return {
            "recall": tp / (tp + fn) if tp + fn else None,
            "precision": tp / (tp + fp) if tp + fp else None,
            "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        }


def detector(flag: FraudFlag) -> str:
    """A readable name for the check that raised ``flag``."""
    details = flag.details if isinstance(flag.details, dict) else {}
    if flag.flag_type == "duplicate":
        matched = details.get("matched_on") or ["image"]
        return "Duplicate (" + " + ".join(matched) + ")"
    return details.get("rule_name") or flag.flag_type


async def evaluate(db: AsyncSession, tenant_id: int) -> Report:
    result = await db.execute(
        select(Receipt).options(selectinload(Receipt.fraud_flags)).where(Receipt.tenant_id == tenant_id)
    )
    by_label: dict[str, Tally] = {}
    for receipt in result.scalars():
        items = receipt.items if isinstance(receipt.items, dict) else {}
        label = (items.get("synthetic") or {}).get("label")
        if label is None:
            continue  # not a synthetic receipt
        tally = by_label.setdefault(label, Tally())
        scored = [f for f in receipt.fraud_flags if not is_shadow(f)]
        shadow = [f for f in receipt.fraud_flags if is_shadow(f)]
        tally.receipts += 1
        tally.caught += bool(scored)
        tally.shadow_only += bool(shadow) and not scored
        tally.detectors.update({detector(f) for f in scored})
        tally.shadow.update({detector(f) for f in shadow})
    return Report(by_label)


def format_report(report: Report) -> str:
    def pct(n, d):
        return f"{n / d:5.0%}" if d else "    -"

    out = ["Detection on planted fraud (caught = at least one scored flag)", ""]
    out.append(f"{'Scheme':<20}{'ACFE category':<24}{'Planted':>8}{'Caught':>8}{'':>6}  Caught by")
    for label in SCHEMES:
        t = report.by_label.get(label)
        if not t:
            continue
        by = ", ".join(f"{name} ({n})" for name, n in t.detectors.most_common()) or "-"
        if t.shadow_only:
            by += f"; shadow-only on {t.shadow_only}"
        out.append(f"{label:<20}{SCHEMES[label]:<24}{t.receipts:>8}{t.caught:>8}{pct(t.caught, t.receipts):>6}  {by}")

    fraud, legit, rates = report.fraud, report.legit, report.rates()
    out += [
        "",
        f"Fraud receipts:  {fraud.caught} of {fraud.receipts} caught "
        f"(recall {pct(fraud.caught, fraud.receipts).strip()})",
        f"Legit receipts:  {legit.caught} of {legit.receipts} flagged "
        f"(false-positive rate {pct(legit.caught, legit.receipts).strip()})",
        f"Precision:       {rates['precision']:.0%} of flagged receipts were planted fraud"
        if rates["precision"] is not None else "Precision:       -",
        "",
        "By detector (receipts flagged, scored flags only):",
        f"  {'Detector':<36}{'Fraud':>7}{'Legit':>7}  Precision",
    ]
    names = set(fraud.detectors) | set(legit.detectors)
    for name in sorted(names, key=lambda n: -(fraud.detectors[n] + legit.detectors[n])):
        f, l_ = fraud.detectors[name], legit.detectors[name]
        out.append(f"  {name:<36}{f:>7}{l_:>7}  {pct(f, f + l_)}")
    shadow = Counter()
    for t in report.by_label.values():
        shadow.update(t.shadow)
    if shadow:
        out += ["", "Shadow-mode signals (recorded, not scored): "
                + ", ".join(f"{name} on {n} receipts" for name, n in shadow.most_common())]
    return "\n".join(out)


async def _main() -> None:
    from app.database import async_session

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant-id", type=int, required=True)
    args = parser.parse_args()
    async with async_session() as db:
        print(format_report(await evaluate(db, args.tenant_id)))


if __name__ == "__main__":
    asyncio.run(_main())
