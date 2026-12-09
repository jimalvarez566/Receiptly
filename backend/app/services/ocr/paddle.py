"""PaddleOCR engine.

Paddle detects text as independent boxes, not lines: on a receipt the quantity,
the item name and its price ("1", "Rainbow Roll", "$15.95") come back as three
separate detections. The parsers in common.py expect lines, so this module rebuilds
them from box geometry first:

* Rows — boxes whose vertical centres agree to within half a glyph height are
  one printed line, read left to right. Centres are measured after undoing the
  page's dominant tilt, so a phone photo taken at a slight angle still pairs a
  description on the left with its price on the right.
* Merchant — glyph height is measured along each box's own left/right edges
  rather than from its axis-aligned bounding box, which a tilted line inflates.
  The footer cutoff is taken relative to where the text sits, not the image
  edges, since a photo includes table and background around the receipt.
* Text region — the tilted rectangle around all the text on the first page,
  returned for duplicate detection to hash in place of the whole photo.
"""

import logging
import math
import statistics
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from app.config import settings
from app.services.ocr.common import (
    OCRResult,
    TextLine,
    _load_images,
    _parse_fields,
    _pick_merchant,
)

logger = logging.getLogger(__name__)

# Recognitions below this score are mostly separator rows ("*****") and
# smudges; real text on receipts scores well above it.
_MIN_SCORE = 0.5

# Two boxes are on the same row when their centres differ by less than this
# fraction of the shorter box's height.
_ROW_TOLERANCE = 0.5

# Stray text (see _main_block), in glyph heights: centred this far outside the
# text column, or this far above or below the rest, in a group this small.
_STRAY_SIDE_GAP = 3
_STRAY_END_GAP = 8
_STRAY_END_MAX_BOXES = 2

_pipeline = None
_pipeline_lock = threading.Lock()


def _get_pipeline():
    """Build the PaddleOCR pipeline on first use and reuse it; loading models takes seconds.

    Model size comes from ``settings.OCR_PADDLE_MODEL``. Document unwarping and
    orientation models are left off: they add latency and memory, and their
    effect on receipts should be measured with the eval harness before turning
    them on.
    """
    global _pipeline
    with _pipeline_lock:
        if _pipeline is None:
            from paddleocr import PaddleOCR  # heavy import; deferred until the first receipt
            size = settings.OCR_PADDLE_MODEL
            _pipeline = PaddleOCR(
                lang="en",
                text_detection_model_name=f"PP-OCRv6_{size}_det",
                text_recognition_model_name=f"PP-OCRv6_{size}_rec",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
        return _pipeline


@dataclass
class _Box:
    text: str
    x: float        # centre, in the de-tilted frame
    y: float
    height: float   # glyph height along the box's own edges


def _page_angle(polys: list[np.ndarray]) -> float:
    """Median baseline angle of the wider boxes, in radians."""
    angles = []
    for p in polys:
        dx, dy = p[1][0] - p[0][0], p[1][1] - p[0][1]
        if math.hypot(dx, dy) > 2 * _edge_height(p):
            angles.append(math.atan2(dy, dx))
    return statistics.median(angles) if angles else 0.0


def _edge_height(poly: np.ndarray) -> float:
    """Mean length of the left (top-left → bottom-left) and right (top-right → bottom-right) edges."""
    tl, tr, br, bl = poly[:4]
    return (math.dist(tl, bl) + math.dist(tr, br)) / 2


def _keep(texts: list[str], scores: list[float], polys: list[np.ndarray]) -> list[tuple[str, np.ndarray]]:
    """Confident, non-empty detections as (text, polygon) pairs."""
    return [(t.strip(), np.asarray(p, dtype=float)) for t, s, p in zip(texts, scores, polys)
            if t.strip() and s >= _MIN_SCORE]


def _to_boxes(keep: list[tuple[str, np.ndarray]], angle: float) -> list[_Box]:
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    boxes = []
    for text, poly in keep:
        cx, cy = poly[:, 0].mean(), poly[:, 1].mean()
        boxes.append(_Box(
            text=text,
            x=cx * cos_a + cy * sin_a,
            y=-cx * sin_a + cy * cos_a,
            height=_edge_height(poly),
        ))
    return boxes


def _group_rows(boxes: list[_Box]) -> list[list[_Box]]:
    """Group boxes into printed rows, top to bottom, each sorted left to right."""
    rows: list[list[_Box]] = []
    for box in sorted(boxes, key=lambda b: b.y):
        if rows:
            row = rows[-1]
            row_y = statistics.fmean(b.y for b in row)
            row_h = statistics.median(b.height for b in row)
            if abs(box.y - row_y) < _ROW_TOLERANCE * min(box.height, row_h):
                row.append(box)
                continue
        rows.append([box])
    return [sorted(row, key=lambda b: b.x) for row in rows]


def _to_lines(rows: list[list[_Box]]) -> list[TextLine]:
    """Join each row into a line.

    A row's height is that of its longest box, not its tallest: a short "$15.95"
    or "(1)" box beside an item name is padded taller by its glyphs and would
    otherwise make an item row outrank the store name.
    """
    return [
        TextLine(
            text=" ".join(b.text for b in row),
            top=min(b.y - b.height / 2 for b in row),
            height=max(row, key=lambda b: len(b.text)).height,
        )
        for row in rows
    ]


def _main_block(polys: list[np.ndarray], angle: float) -> list[np.ndarray]:
    """The detections that belong to the receipt, dropping stray text around it.

    A phone photo can include other printed text: a laptop, a cable, another
    document. Boxes centred well to the side of the receipt's text column, or
    one or two boxes cut off from the top or bottom of the text by a wide gap,
    are taken to be something else in the photo.
    """
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    boxes = []
    for p in polys:
        xr = p[:, 0] * cos_a + p[:, 1] * sin_a
        yr = -p[:, 0] * sin_a + p[:, 1] * cos_a
        boxes.append((p, float(xr.min()), float(xr.max()), float(yr.mean())))
    glyph = statistics.median(_edge_height(p) for p in polys)

    left = float(np.percentile([b[1] for b in boxes], 10)) - _STRAY_SIDE_GAP * glyph
    right = float(np.percentile([b[2] for b in boxes], 90)) + _STRAY_SIDE_GAP * glyph
    boxes = sorted((b for b in boxes if left <= (b[1] + b[2]) / 2 <= right), key=lambda b: b[3])

    def trim_start(bs):
        for i in range(min(_STRAY_END_MAX_BOXES, len(bs) - 1)):
            if abs(bs[i + 1][3] - bs[i][3]) > _STRAY_END_GAP * glyph:
                return bs[i + 1:]
        return bs

    boxes = trim_start(trim_start(boxes)[::-1])[::-1]
    return [b[0] for b in boxes]


def _text_region(
    polys: list[np.ndarray], angle: float, size: tuple[int, int]
) -> list[tuple[float, float]] | None:
    """The rectangle around all of a page's text, padded by one glyph height.

    The rectangle follows the page's tilt, so two photos of one receipt give
    the same crop of the paper whatever the table, framing or angle. Corners
    are top-left, top-right, bottom-right, bottom-left, as fractions of the
    page's width and height (they may fall slightly outside 0-1 when text
    reaches the image edge).
    """
    if not polys:
        return None
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    pts = np.vstack([p[:4] for p in polys])
    # Into the de-tilted frame, as in _to_boxes
    xr = pts[:, 0] * cos_a + pts[:, 1] * sin_a
    yr = -pts[:, 0] * sin_a + pts[:, 1] * cos_a
    pad = statistics.median(_edge_height(p) for p in polys)
    x0, x1 = xr.min() - pad, xr.max() + pad
    y0, y1 = yr.min() - pad, yr.max() + pad

    width, height = size
    return [
        (round(float((x * cos_a - y * sin_a) / width), 5),
         round(float((x * sin_a + y * cos_a) / height), 5))
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    ]


def _read_page(img: Image.Image) -> tuple[list[TextLine], list[tuple[float, float]] | None]:
    """OCR one page image; return its reconstructed lines (top to bottom) and text region."""
    # Phone photos store rotation in EXIF; Paddle takes a BGR array like OpenCV.
    rgb = ImageOps.exif_transpose(img).convert("RGB")
    bgr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])

    pipeline = _get_pipeline()
    with _pipeline_lock:  # one predictor shared across upload threads
        page = pipeline.predict(bgr)[0]

    keep = _keep(page["rec_texts"], page["rec_scores"], page["rec_polys"])
    if not keep:
        return [], None
    polys = [p for _, p in keep]
    angle = _page_angle(polys)
    lines = _to_lines(_group_rows(_to_boxes(keep, angle)))
    return lines, _text_region(_main_block(polys, angle), angle, rgb.size)


def extract(file_path: str) -> OCRResult:
    """Run PaddleOCR on a receipt file and return structured extracted data.

    Populates:
    - merchant: store / restaurant name
    - transaction_date: date of purchase
    - transaction_time: time of purchase (string, e.g. "2:34 PM")
    - total_amount: grand total as Decimal
    - line_items: list of {"description": str, "amount": float}
    - raw_text: the reconstructed rows, so it reads like a printed receipt
      rather than a list of detections
    - confidence: rough 0-100 score based on how many fields were extracted

    Never raises: any failure, including Paddle or its models failing to load,
    is logged and returns an empty result, so OCR never fails an upload.
    """
    result = OCRResult(engine="paddle")

    try:
        images = _load_images(Path(file_path))
        if not images:
            return result

        read = [_read_page(img) for img in images]
        pages = [lines for lines, _ in read]
        raw_text = "\n".join(line.text for lines in pages for line in lines)
        result.text_region = read[0][1]

        # Merchant: tallest line in the upper 60 % of the first page's text
        first = pages[0]
        merchant = None
        if first:
            text_top = min(l.top for l in first)
            text_bottom = max(l.top + l.height for l in first)
            merchant = _pick_merchant(first, zone_bottom=text_top + 0.60 * (text_bottom - text_top))

        _parse_fields(result, raw_text, merchant)

    except Exception:
        logger.exception("OCR extraction failed for %s", file_path)

    return result
