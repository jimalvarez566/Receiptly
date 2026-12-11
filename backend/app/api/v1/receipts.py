import asyncio
import logging
import os
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request, Response, UploadFile
from slowapi import Limiter
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import supabase_client
from app.auth import (
    ROLE_ADMIN,
    RequestContext,
    can_delete_receipt,
    can_view_receipt,
    get_current_context,
    require_admin,
)
from app.config import settings
from app.database import get_db
from app.models.fraud_flag import FraudFlag
from app.models.receipt import Receipt
from app.ratelimit import client_ip
from app.schemas.receipt import ReceiptImageUrl, ReceiptListResponse, ReceiptResponse, ReviewRequest, ReviewResponse
from app.services.duplicate_detector import compute_image_hash
from app.services.fraud_detection_pipeline import run_fraud_pipeline
from app.services.fraud_scorer import is_shadow
from app.services.gemini_explainer import call_gemini
from app.services.ocr import extract_receipt_data
from app.services.receipt_deletion import remove_receipt
from app.services.receipt_presenter import present_receipts
from app.services.receipt_reports import receipt_stats, receipts_to_csv
from app.services.upload_images import (
    ALLOWED_EXTENSIONS,
    UnreadableImage,
    normalize_upload,
)

limiter = Limiter(key_func=client_ip)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/receipts", tags=["receipts"])


async def _get_receipt_for(context: RequestContext, receipt_id: int, db: AsyncSession) -> Receipt:
    """Load a receipt in the caller's business and enforce role visibility."""
    result = await db.execute(
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(Receipt.id == receipt_id, Receipt.tenant_id == context.tenant_id)
    )
    receipt = result.scalar_one_or_none()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    if not can_view_receipt(context, receipt):
        raise HTTPException(status_code=403, detail="You can't view this receipt")
    return receipt


def _visible_to(context: RequestContext) -> list:
    """Conditions limiting receipts to the caller's business and role."""
    filters = [Receipt.tenant_id == context.tenant_id]
    if context.role != ROLE_ADMIN:
        filters.append(Receipt.submitted_by_user_id == context.user_id)
    return filters


CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".pdf": "application/pdf",
}


@router.post("/upload", response_model=ReceiptResponse, status_code=201)
async def upload_receipt(
    file: UploadFile,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> ReceiptResponse:
    """Upload a receipt image, store it in Supabase Storage, and create a row
    scoped to the caller's active business.

    OCR runs automatically on the uploaded file, followed by the full fraud
    detection pipeline, before the response is returned.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"File type '{ext}' not allowed. "
                f"Accepted: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            ),
        )

    contents = await file.read()
    if len(contents) > settings.max_file_size_bytes:
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds maximum size of {settings.MAX_FILE_SIZE_MB}MB",
        )

    loop = asyncio.get_event_loop()
    try:
        contents, ext = await loop.run_in_executor(None, normalize_upload, contents, ext)
    except UnreadableImage as exc:
        raise HTTPException(
            status_code=400,
            detail="The photo could not be read. Try another file or save it as a JPEG.",
        ) from exc

    # Write to a temp file so OCR / perceptual hashing (both sync, file-path based)
    # can run against it. The durable copy lives in Supabase Storage, not on disk.
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    tmp_path = tmp.name
    tmp.write(contents)
    tmp.close()

    try:
        # OCR and hash run in a thread pool so they don't block the event loop.
        # The hash covers only the text OCR found, so it waits for OCR.
        ocr = await loop.run_in_executor(None, extract_receipt_data, tmp_path)
        image_hash = await loop.run_in_executor(
            None, compute_image_hash, tmp_path, ocr.text_region
        )

        object_path = f"{context.tenant_id}/{uuid.uuid4().hex}{ext}"
        try:
            await supabase_client.upload_object(object_path, contents, CONTENT_TYPES[ext])
        except Exception as exc:  # storage failure — do not create a row
            logger.error("Storage upload failed for %s: %s", object_path, exc)
            raise HTTPException(status_code=502, detail="File storage failed") from exc

        receipt = Receipt(
            image_path=object_path,
            tenant_id=context.tenant_id,
            submitted_by_user_id=context.user_id,
            status="pending",
        )
        receipt.merchant = ocr.merchant
        receipt.amount = ocr.total_amount
        receipt.transaction_date = ocr.transaction_date
        receipt.items = {
            "line_items": ocr.line_items,
            "transaction_time": ocr.transaction_time,
            "raw_text": ocr.raw_text,
        }
        receipt.ocr_confidence = ocr.confidence
        receipt.ocr_method = ocr.engine
        receipt.analyzed_at = datetime.utcnow()
        receipt.image_hash = image_hash  # may be None if hashing failed

        db.add(receipt)
        try:
            await db.flush()
        except Exception:
            try:
                await supabase_client.delete_object(object_path)
            except Exception:  # noqa: BLE001 — cleanup is best-effort
                logger.warning(
                    "Failed to delete orphaned storage object %s after DB error",
                    object_path,
                )
            raise

        await run_fraud_pipeline(receipt, db)
        await db.refresh(receipt, attribute_names=["fraud_flags"])

        logger.info(
            "Created receipt %s for tenant %s (%d bytes)",
            receipt.id, context.tenant_id, len(contents),
        )
        return (await present_receipts([receipt], context, db))[0]
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


@router.post("/{receipt_id}/analyze", response_model=ReceiptResponse)
async def analyze_receipt(
    receipt_id: int,
    context: RequestContext = Depends(require_admin("re-run fraud analysis")),
    db: AsyncSession = Depends(get_db),
) -> Receipt:
    """Run the full fraud detection pipeline on an existing receipt.

    Safe to call multiple times — existing fraud flags are cleared before
    each run so results always reflect the current policy rules.

    Returns 400 if the receipt has not been OCR-processed yet (status=pending).
    """
    result = await db.execute(
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(Receipt.id == receipt_id, Receipt.tenant_id == context.tenant_id)
    )
    receipt = result.scalar_one_or_none()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    if receipt.status == "pending":
        raise HTTPException(
            status_code=400,
            detail="Receipt has not been OCR-processed yet; upload again or wait.",
        )

    # Clear flags and cached explanation from any previous run
    await db.execute(delete(FraudFlag).where(FraudFlag.receipt_id == receipt_id))
    receipt.explanation = None

    receipt.analyzed_at = datetime.utcnow()
    await run_fraud_pipeline(receipt, db)

    await db.refresh(receipt, attribute_names=["fraud_flags"])
    return receipt


@router.post("/{receipt_id}/explain")
@limiter.limit("5/day")
async def explain_receipt(
    request: Request,
    receipt_id: int,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return a plain-English explanation of the fraud risk score via Gemini 3.5 Flash-Lite.

    The result is cached on the receipt record. Subsequent calls return the cached
    value without calling Gemini again. Cleared when the receipt is re-analyzed.
    Rate limited to 5 requests per day per IP.
    """
    receipt = await _get_receipt_for(context, receipt_id, db)

    # The explanation covers the score, which shadow-mode flags don't affect
    scored_flags = [f for f in receipt.fraud_flags if not is_shadow(f)]
    if not scored_flags:
        raise HTTPException(status_code=400, detail="Receipt has no scored fraud flags — nothing to explain")

    if receipt.explanation:
        return {"explanation": receipt.explanation}

    if not settings.GEMINI_API_KEY:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured")

    try:
        explanation = await asyncio.get_event_loop().run_in_executor(
            None, call_gemini, receipt, scored_flags
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    receipt.explanation = explanation
    await db.flush()

    logger.info("Cached Gemini explanation for receipt %d", receipt_id)
    return {"explanation": explanation}


@router.patch("/{receipt_id}/review", response_model=ReviewResponse)
async def review_receipt(
    receipt_id: int,
    body: ReviewRequest,
    context: RequestContext = Depends(require_admin("approve or reject receipts")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Approve or reject a receipt after human review.

    Sets status to 'approved' or 'rejected' and records the review timestamp.
    When the receipt has duplicate flags the response includes
    original_receipt_id — the earliest submission it was flagged as a
    duplicate of — so reviewers can distinguish the original from a re-submission.

    Note: the optional review note is logged but not yet persisted
    (requires a schema migration to add a review_note column).
    """
    result = await db.execute(
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(Receipt.id == receipt_id, Receipt.tenant_id == context.tenant_id)
    )
    receipt = result.scalar_one_or_none()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    if receipt.status == "pending":
        raise HTTPException(
            status_code=400,
            detail="Receipt has not been processed yet and cannot be reviewed.",
        )

    receipt.status = body.decision
    receipt.reviewed_at = datetime.utcnow()

    if body.note:
        logger.info("Review note for receipt %d: %s", receipt_id, body.note)

    # Find the earliest receipt this one's duplicate flags point at, so
    # reviewers know whether they are looking at the original or a copy.
    # (Near-duplicate photos rarely share an exact hash, so the flags are the
    # record of what matched.) Scoped to the caller's business — a duplicate
    # chain never crosses tenants.
    original_receipt_id: int | None = None
    duplicate_ids = {
        f.details.get("duplicate_receipt_id")
        for f in receipt.fraud_flags
        if f.flag_type == "duplicate" and isinstance(f.details, dict)
    } - {None}
    if duplicate_ids:
        earliest = await db.execute(
            select(Receipt.id)
            .where(Receipt.id.in_(duplicate_ids))
            .where(Receipt.tenant_id == context.tenant_id)
            .where(Receipt.id != receipt_id)
            .order_by(Receipt.created_at.asc())
            .limit(1)
        )
        original_receipt_id = earliest.scalar_one_or_none()

    await db.flush()

    logger.info(
        "Receipt %d %s by reviewer (original_receipt_id=%s)",
        receipt_id, body.decision, original_receipt_id,
    )

    response_data = ReceiptResponse.model_validate(receipt).model_dump()
    response_data["original_receipt_id"] = original_receipt_id
    return response_data


# /stats and /export must stay above /{receipt_id}.
@router.get("/stats")
async def get_receipt_stats(
    range_key: Literal["30d", "90d", "12m", "all"] = Query("all", alias="range"),
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Dashboard numbers over the receipts the caller may see.

    ``range`` scopes spend over time, spend by category, flags by type and
    (admins only) the per-employee table; see ``receipt_stats``.
    """
    is_admin = context.role == ROLE_ADMIN
    stats = await receipt_stats(
        db, _visible_to(context), datetime.utcnow().date(), range_key, include_employees=is_admin
    )
    if is_admin:
        await _name_employees(stats["employees"], context)
    return stats


# Member emails looked up from Supabase Auth: user id -> (email or None, expiry)
_EMAIL_CACHE: dict[str, tuple[str | None, float]] = {}
_EMAIL_TTL_SECONDS = 600


async def _name_employees(employees: list[dict], context: RequestContext) -> None:
    """Fill in names the roster didn't give: the caller's own email, or the
    member's account email. A lookup that fails leaves the name empty."""
    now = time.monotonic()
    missing = []
    for row in employees:
        if row["name"]:
            continue
        if row["user_id"] == str(context.user_id):
            row["name"] = context.email or "You"
        elif (hit := _EMAIL_CACHE.get(row["user_id"])) and hit[1] > now:
            row["name"] = hit[0]
        else:
            missing.append(row)

    async def _lookup(row: dict) -> None:
        try:
            email = await asyncio.wait_for(supabase_client.get_user_email(row["user_id"]), 3)
        except Exception as exc:  # noqa: BLE001 — a name is nice to have
            logger.warning("Couldn't look up member %s: %s", row["user_id"], type(exc).__name__)
            return
        _EMAIL_CACHE[row["user_id"]] = (email, now + _EMAIL_TTL_SECONDS)
        row["name"] = email

    await asyncio.gather(*(_lookup(row) for row in missing[:50]))


@router.get("/export")
async def export_receipts(
    status: str | None = None,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Download the receipts the caller may see as CSV."""
    query = (
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(*_visible_to(context))
        .order_by(Receipt.created_at.desc())
    )
    if status:
        query = query.where(Receipt.status == status)
    receipts = list((await db.execute(query)).scalars().all())
    return Response(
        content=receipts_to_csv(await present_receipts(receipts, context, db)),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="receipts.csv"'},
    )


@router.get("/{receipt_id}/image-url", response_model=ReceiptImageUrl)
async def get_receipt_image_url(
    receipt_id: Annotated[int, PathParam(ge=1, le=2**31 - 1)],
    response: Response,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> ReceiptImageUrl:
    """Return a short-lived signed URL for the receipt's file (visibility enforced first)."""
    receipt = await _get_receipt_for(context, receipt_id, db)
    ttl = settings.RECEIPT_IMAGE_URL_TTL_SECONDS
    try:
        url = await supabase_client.create_signed_url(receipt.image_path, ttl)
    except supabase_client.StorageObjectNotFound:
        raise HTTPException(status_code=404, detail="Receipt image not found")
    except Exception as exc:
        logger.error(
            "Signing receipt image URL failed for receipt %s: %s", receipt_id, type(exc).__name__
        )
        raise HTTPException(
            status_code=502, detail="Couldn't load the receipt image. Try again."
        )
    response.headers["Cache-Control"] = "no-store"
    kind = "pdf" if receipt.image_path.lower().endswith(".pdf") else "image"
    return ReceiptImageUrl(url=url, expires_in=ttl, kind=kind)


@router.get("/{receipt_id}", response_model=ReceiptResponse)
async def get_receipt(
    receipt_id: int,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> ReceiptResponse:
    """Retrieve a receipt by ID within the caller's active business."""
    receipt = await _get_receipt_for(context, receipt_id, db)
    return (await present_receipts([receipt], context, db))[0]


@router.delete("/{receipt_id}", status_code=204)
async def delete_receipt(
    receipt_id: Annotated[int, PathParam(ge=1, le=2**31 - 1)],
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a receipt and its file, e.g. one uploaded by mistake.

    Admins can delete any receipt in their business; members only their own,
    until it has been approved or rejected. Unreviewed receipts flagged as
    matching this one lose those flags and are rescored (see receipt_deletion).
    """
    receipt = await _get_receipt_for(context, receipt_id, db)
    if not can_delete_receipt(context, receipt):
        raise HTTPException(
            status_code=403,
            detail=f"This receipt has been {receipt.status}, so only an admin can delete it",
        )

    image_path = receipt.image_path
    await remove_receipt(receipt, db)
    # Commit before removing the file: if that fails, a stray file is left
    # behind, never a receipt whose image is missing.
    await db.commit()
    try:
        await supabase_client.delete_object(image_path)
    except Exception as exc:  # noqa: BLE001 — the receipt is already gone
        logger.warning(
            "Deleted receipt %d but not its file %s: %s", receipt_id, image_path, exc
        )

    logger.info("Receipt %d deleted by user %s", receipt_id, context.user_id)
    return Response(status_code=204)


@router.get("", response_model=ReceiptListResponse)
async def list_receipts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status: str | None = None,
    context: RequestContext = Depends(get_current_context),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """List receipts for the caller's active business."""
    query = (
        select(Receipt)
        .options(selectinload(Receipt.fraud_flags))
        .where(Receipt.tenant_id == context.tenant_id)
    )
    count_query = select(func.count(Receipt.id)).where(
        Receipt.tenant_id == context.tenant_id
    )

    if context.role != ROLE_ADMIN:
        query = query.where(Receipt.submitted_by_user_id == context.user_id)
        count_query = count_query.where(Receipt.submitted_by_user_id == context.user_id)

    if status:
        query = query.where(Receipt.status == status)
        count_query = count_query.where(Receipt.status == status)

    total = (await db.execute(count_query)).scalar_one()
    offset = (page - 1) * per_page
    query = query.order_by(Receipt.created_at.desc()).offset(offset).limit(per_page)
    result = await db.execute(query)
    receipts = list(result.scalars().all())

    return {
        "receipts": await present_receipts(receipts, context, db),
        "total": total,
        "page": page,
        "per_page": per_page,
    }
