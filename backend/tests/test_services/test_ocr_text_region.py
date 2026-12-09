"""The text region Paddle's detections give duplicate detection to hash."""
import math

import numpy as np
import pytest

from app.services.ocr.paddle import _main_block, _page_angle, _text_region


def _box(x, y, w, h, angle=0.0):
    """A detection polygon (tl, tr, br, bl) of a w x h box at (x, y), rotated about the origin."""
    c, s = math.cos(angle), math.sin(angle)
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return np.array([(px * c - py * s, px * s + py * c) for px, py in pts], dtype=float)


def _flat(points):
    return [v for point in points for v in point]


def test_no_text_has_no_region():
    assert _text_region([], 0.0, (100, 100)) is None


def test_upright_region_is_text_bounds_padded_by_a_glyph():
    polys = [_box(100, 100, 300, 20), _box(120, 140, 200, 20), _box(100, 400, 250, 20)]
    region = _text_region(polys, _page_angle(polys), (1000, 1000))
    # Pad = median glyph height (20 px) on every side
    assert _flat(region) == pytest.approx(_flat([(0.08, 0.08), (0.42, 0.08), (0.42, 0.44), (0.08, 0.44)]))


def test_tilted_region_follows_the_page():
    angle = math.radians(6)
    polys = [_box(300, 100, 300, 20, angle), _box(300, 400, 300, 20, angle)]
    region = _text_region(polys, _page_angle(polys), (1000, 1000))

    # Undo the tilt: the corners are the upright bounds (280..620, 80..440)
    c, s = math.cos(-angle), math.sin(-angle)
    upright = [((x * 1000) * c - (y * 1000) * s, (x * 1000) * s + (y * 1000) * c) for x, y in region]
    assert _flat(upright) == pytest.approx(_flat([(280, 80), (620, 80), (620, 440), (280, 440)]), abs=0.1)


# ---------------------------------------------------------------------------
# Stray text around the receipt
# ---------------------------------------------------------------------------


def _receipt_column(n=20):
    """n lines of a receipt column: left-aligned names and right-aligned prices."""
    boxes = []
    for i in range(n):
        y = 100 + 40 * i
        boxes += [_box(300, y, 150, 20), _box(560, y, 60, 20)]
    return boxes


def test_receipt_text_is_all_kept():
    polys = _receipt_column()
    assert len(_main_block(polys, 0.0)) == len(polys)


def test_text_beside_the_receipt_is_dropped():
    """Real photo: 'NKER' printed on a cable next to the receipt."""
    polys = _receipt_column()
    cable = _box(950, 120, 80, 20)
    kept = _main_block(polys + [cable], 0.0)
    assert len(kept) == len(polys)
    assert not any(p is cable for p in kept)


def test_lone_text_far_above_the_receipt_is_dropped():
    polys = _receipt_column()
    laptop = _box(320, -400, 100, 20)
    assert len(_main_block([laptop] + polys, 0.0)) == len(polys)


def test_footer_after_a_qr_code_is_kept():
    """A gap with several lines after it is the receipt's own footer."""
    polys = _receipt_column()
    footer = [_box(300, 1300 + 30 * i, 200, 20) for i in range(4)]
    assert len(_main_block(polys + footer, 0.0)) == len(polys) + 4
