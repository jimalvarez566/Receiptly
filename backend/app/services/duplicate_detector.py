import logging
from pathlib import Path

import imagehash
import numpy as np
from PIL import Image, ImageFilter, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fraud_flag import FraudFlag
from app.models.receipt import Receipt
from app.utils.text import normalize, printed_times

logger = logging.getLogger(__name__)

# Marks hashes of the receipt's text region (see compute_image_hash). Hashes
# without it are from before, when the whole photo was hashed; the two kinds
# aren't comparable, so each is only compared with its own kind.
HASH_PREFIX = "t1:"

# Hamming distance at or below this value is considered a duplicate. Out of 64
# bits, two photos of one receipt typically differ by 2-10; different receipts,
# including two from the same store, by 14 or more.
_DUPLICATE_THRESHOLD = 10

# Content match (see _content_matches): how alike two receipts' words must be,
# and the confidence of a match.
_MIN_TEXT_SIMILARITY = 0.5
_CONTENT_CONFIDENCE = 95.0

# The crop is shrunk to this many pixels on its long side before hashing; the
# hash only looks at a 9x8 thumbnail, so detail beyond this is wasted work.
_WORKING_SIZE = 512


def compute_image_hash(
    file_path: str,
    text_region: list[tuple[float, float]] | None = None,
) -> str | None:
    """Compute a perceptual hash of a receipt image or PDF first page.

    ``text_region`` is OCR's rectangle around the first page's text
    (``OCRResult.text_region``). Hashing only that crop is what lets two photos
    of the same receipt match: a whole phone photo is mostly table, and moving
    the camera changes the hash more than changing the receipt does. The crop
    is flattened to a rectangle, shadows are evened out, and a difference hash
    (dHash) is taken. Without a region (OCR read no text) the whole image is
    hashed the same way, which still catches the same file uploaded twice.

    Returns the hash as ``HASH_PREFIX`` + 16 hex characters, or None on failure.
    """
    path = Path(file_path)
    try:
        img = _first_page(path)
        if img is None:
            return None
        gray = ImageOps.exif_transpose(img).convert("L")
        if text_region:
            gray = _crop_region(gray, text_region)
        gray.thumbnail((_WORKING_SIZE, _WORKING_SIZE), Image.Resampling.LANCZOS)
        return HASH_PREFIX + str(imagehash.dhash(_even_lighting(gray)))

    except Exception:
        logger.exception("Failed to compute image hash for %s", file_path)
        return None


def _first_page(path: Path) -> Image.Image | None:
    if path.suffix.lower() == ".pdf":
        try:
            from pdf2image import convert_from_path
        except ImportError:
            logger.warning("pdf2image not available; cannot hash PDF %s", path.name)
            return None
        pages = convert_from_path(str(path), last_page=1)
        return pages[0] if pages else None
    return Image.open(path)


def _crop_region(gray: Image.Image, region: list[tuple[float, float]]) -> Image.Image:
    """Warp the (possibly tilted) region to an upright rectangle."""
    w, h = gray.size
    tl, tr, br, bl = [(x * w, y * h) for x, y in region]
    out_w = max(1, round((_dist(tl, tr) + _dist(bl, br)) / 2))
    out_h = max(1, round((_dist(tl, bl) + _dist(tr, br)) / 2))
    # PIL's QUAD takes the source corners as upper-left, lower-left, lower-right, upper-right.
    # Padding past the image edge is filled white, like the paper margin it stands for.
    return gray.transform(
        (out_w, out_h), Image.Transform.QUAD, (*tl, *bl, *br, *tr),
        resample=Image.Resampling.BILINEAR, fillcolor=255,
    )


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _even_lighting(gray: Image.Image) -> Image.Image:
    """Divide out shadows and uneven light, then stretch to full contrast.

    Each pixel is compared with a heavily blurred copy (the local paper
    brightness), so a shadow across half the receipt doesn't change the hash.
    """
    radius = max(gray.size) / 30
    background = np.asarray(gray.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32)
    ratio = np.minimum(np.asarray(gray, dtype=np.float32) / np.maximum(background, 1.0), 1.0)
    lo, hi = float(ratio.min()), float(ratio.max())
    if hi > lo:
        ratio = (ratio - lo) / (hi - lo)
    return Image.fromarray((ratio * 255).astype(np.uint8))


def _parse(hash_str: str) -> tuple[bool, imagehash.ImageHash]:
    """(is a text-region hash, parsed hash)."""
    if hash_str.startswith(HASH_PREFIX):
        return True, imagehash.hex_to_hash(hash_str[len(HASH_PREFIX):])
    return False, imagehash.hex_to_hash(hash_str)


async def detect_duplicates(
    receipt: Receipt,
    db: AsyncSession,
) -> list[FraudFlag]:
    """Find other receipts in the business that are copies of this one.

    Either of two signals is enough:

    * image: the text-region hashes are within ``_DUPLICATE_THRESHOLD`` bits
      (the same picture uploaded again, or a near-identical photo);
    * content: the receipts print the same total, date and time and their
      text reads alike (another photo of the same receipt; crumpling it or
      photographing it on another table changes the image too much to hash).

    Returns one FraudFlag ORM object (not yet added to the session) per
    matching receipt.
    """
    image = await _image_matches(receipt, db)
    content = await _content_matches(receipt, db)

    flags: list[FraudFlag] = []
    for other_id in sorted(image.keys() | content):
        distance = image.get(other_id)
        same_content = other_id in content
        matched_on = [s for s, hit in (("image", distance is not None), ("content", same_content)) if hit]
        if distance is not None:
            description = (
                f"Receipt image is nearly identical to receipt #{other_id} "
                f"(similarity distance: {distance}/64)."
            )
            if same_content:
                description += " It also prints the same total, date and time."
            confidence = round(100 - distance / 64 * 100, 2)
        else:
            description = (
                f"Same total, date and time as receipt #{other_id}, and the text reads "
                "the same: likely another photo of the same receipt."
            )
            confidence = 0.0
        if same_content:
            confidence = max(confidence, _CONTENT_CONFIDENCE)

        logger.warning(
            "Duplicate detected: receipt %d matches receipt %d (%s)",
            receipt.id, other_id, ", ".join(matched_on),
        )
        details = {"duplicate_receipt_id": other_id, "matched_on": matched_on}
        if distance is not None:
            details["hash_distance"] = distance
        flags.append(FraudFlag(
            receipt_id=receipt.id,
            flag_type="duplicate",
            severity="high",
            description=description,
            details=details,
            confidence_score=confidence,
        ))

    return flags


async def _image_matches(receipt: Receipt, db: AsyncSession) -> dict[int, int]:
    """{receipt id: Hamming distance} for the business's receipts whose image
    hash (of the same kind) is within the threshold, unless what the two
    receipts print rules it out (see ``_contradicts``).

    At hash resolution a receipt is lines of text of roughly these lengths,
    so two receipts from one store's template (the same coffee order on two
    days) can hash alike. The printed details tell them apart.
    """
    if receipt.image_hash is None:
        return {}
    try:
        is_region_hash, current = _parse(receipt.image_hash)
    except Exception:
        logger.warning("Receipt %d has an unreadable image hash %r", receipt.id, receipt.image_hash)
        return {}

    same_kind = Receipt.image_hash.startswith(HASH_PREFIX, autoescape=True)
    result = await db.execute(
        select(Receipt.id, Receipt.image_hash, Receipt.amount, Receipt.transaction_date, Receipt.items)
        .where(Receipt.tenant_id == receipt.tenant_id)
        .where(Receipt.image_hash.is_not(None))
        .where(same_kind if is_region_hash else ~same_kind)
        .where(Receipt.id != receipt.id)
    )

    mine = (receipt.amount, receipt.transaction_date, printed_times(_raw_text(receipt.items)))
    matches: dict[int, int] = {}
    for existing_id, stored_hash_str, amount, transaction_date, items in result.all():
        try:
            _, stored = _parse(stored_hash_str)
            distance = current - stored
        except Exception:
            logger.warning("Could not compare hash for receipt %d", existing_id)
            continue
        if distance > _DUPLICATE_THRESHOLD:
            continue
        if _contradicts(mine, (amount, transaction_date, printed_times(_raw_text(items)))):
            continue
        # Native ints: NumPy scalars from imagehash aren't JSON-serializable
        matches[int(existing_id)] = int(distance)
    return matches


def _contradicts(a: tuple, b: tuple) -> bool:
    """Whether two receipts' (total, date, printed times) show they're different.

    Only details read on both count: an image match between receipts whose
    text couldn't be read still stands.
    """
    (amount_a, date_a, times_a), (amount_b, date_b, times_b) = a, b
    return (
        (amount_a is not None and amount_b is not None and amount_a != amount_b)
        or (date_a is not None and date_b is not None and date_a != date_b)
        or bool(times_a and times_b and not times_a & times_b)
    )


async def _content_matches(receipt: Receipt, db: AsyncSession) -> set[int]:
    """Ids of the business's receipts that print what this one prints.

    All must hold:
    - the same total;
    - a time of day in common ("10:36");
    - the same transaction date, when both were read; when either wasn't,
      the shared time must be to the second ("10:36:37") to be specific enough;
    - text that reads alike (``_MIN_TEXT_SIMILARITY``), so two stores that
      happen to print the same total, date and time don't match.

    Two purchases of the same thing on different days, or at different times
    on the same day, don't match.
    """
    text = _raw_text(receipt.items)
    if receipt.amount is None or not text:
        return set()
    times = printed_times(text)
    if not times:
        return set()
    words = _words(text)

    result = await db.execute(
        select(Receipt.id, Receipt.transaction_date, Receipt.items)
        .where(Receipt.tenant_id == receipt.tenant_id)
        .where(Receipt.id != receipt.id)
        .where(Receipt.amount == receipt.amount)
    )

    matches: set[int] = set()
    for other_id, other_date, other_items in result.all():
        other_text = _raw_text(other_items)
        shared = times & printed_times(other_text)
        if not shared:
            continue
        if receipt.transaction_date is not None and other_date is not None:
            if receipt.transaction_date != other_date:
                continue
        elif not any(t.count(":") == 2 for t in shared):
            continue
        if _similarity(words, _words(other_text)) < _MIN_TEXT_SIMILARITY:
            continue
        matches.add(int(other_id))
    return matches


def _raw_text(items) -> str:
    text = items.get("raw_text") if isinstance(items, dict) else None
    return text if isinstance(text, str) else ""


def _words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if len(w) >= 3}


def _similarity(a: set[str], b: set[str]) -> float:
    """Share of the two receipts' distinct words that they have in common."""
    union = a | b
    return len(a & b) / len(union) if union else 0.0
