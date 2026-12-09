"""Unit tests for duplicate_detector — hash computation only.

detect_duplicates requires a live DB session and is covered by integration
tests. compute_image_hash is pure file I/O + PIL and is tested here.
"""
import math
import random

import imagehash
import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from app.services.duplicate_detector import (
    HASH_PREFIX,
    _DUPLICATE_THRESHOLD,
    compute_image_hash,
)


def _bits(hash_str):
    assert hash_str.startswith(HASH_PREFIX)
    return imagehash.hex_to_hash(hash_str[len(HASH_PREFIX):])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _save_image(path, color=(128, 64, 32), size=(200, 100), fmt="JPEG"):
    img = Image.new("RGB", size, color=color)
    img.save(path, format=fmt)
    return str(path)


# ---------------------------------------------------------------------------
# Hash computation
# ---------------------------------------------------------------------------

def test_returns_prefixed_hex_string_for_jpg(tmp_path):
    path = _save_image(tmp_path / "receipt.jpg")
    result = compute_image_hash(path)
    assert result is not None
    assert isinstance(result, str)
    # Prefix marks a text-region hash; dHash produces 64 bits = 16 hex characters
    assert result.startswith(HASH_PREFIX)
    assert len(result) == len(HASH_PREFIX) + 16
    int(result[len(HASH_PREFIX):], 16)


def test_returns_prefixed_hex_string_for_png(tmp_path):
    path = _save_image(tmp_path / "receipt.png", fmt="PNG")
    result = compute_image_hash(path)
    assert result is not None
    assert len(result) == len(HASH_PREFIX) + 16


def test_same_image_content_same_hash(tmp_path):
    """Two files with identical pixel data should produce the same hash."""
    path_a = _save_image(tmp_path / "a.jpg")
    path_b = _save_image(tmp_path / "b.jpg")
    assert compute_image_hash(path_a) == compute_image_hash(path_b)


def test_different_images_different_hash(tmp_path):
    """Clearly different images should produce different hashes.

    pHash works on frequency patterns via DCT, so flat solid-color images
    hash identically (no texture = no frequency variation). Use images with
    distinct structure instead.
    """
    import random

    rng = random.Random(42)

    def _noise_image(path, seed):
        r = random.Random(seed)
        img = Image.new("RGB", (200, 200))
        pixels = [(r.randint(0, 255), r.randint(0, 255), r.randint(0, 255))
                  for _ in range(200 * 200)]
        img.putdata(pixels)
        img.save(path, format="PNG")
        return str(path)

    path_a = _noise_image(tmp_path / "a.png", seed=1)
    path_b = _noise_image(tmp_path / "b.png", seed=999)
    assert compute_image_hash(path_a) != compute_image_hash(path_b)


def test_nonexistent_file_returns_none(tmp_path):
    result = compute_image_hash(str(tmp_path / "does_not_exist.jpg"))
    assert result is None


def test_hash_is_stable_across_calls(tmp_path):
    """Same file hashed twice should return the same value."""
    path = _save_image(tmp_path / "receipt.jpg")
    assert compute_image_hash(path) == compute_image_hash(path)


# ---------------------------------------------------------------------------
# Same receipt, photographed twice
# ---------------------------------------------------------------------------

def _receipt(seed: int) -> Image.Image:
    """A synthetic printed receipt: a header and priced lines on white paper."""
    r = random.Random(seed)
    font = ImageFont.load_default(size=16)
    lines = [f"STORE {seed}", "123 MAIN ST", ""]
    for _ in range(r.randint(10, 16)):
        word = "".join(r.choice("ABCDEFGHIJKLMNOPRSTUVWXYZ") for _ in range(r.randint(4, 12)))
        lines.append(f"{word:<16}{r.uniform(1, 40):>8.2f}")
    lines += ["", f"TOTAL{r.uniform(50, 300):>19.2f}", "THANK YOU"]
    img = Image.new("RGB", (300, 40 + 22 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((20, 20 + 22 * i), line, fill="black", font=font)
    return img


def _table(seed: int, size=(900, 1200)) -> Image.Image:
    """A wood-ish background: random brown stripes."""
    r = random.Random(seed)
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    y = 0
    while y < size[1]:
        h = r.randint(3, 25)
        shade = r.randint(60, 130)
        draw.rectangle((0, y, size[0], y + h), fill=(shade, int(shade * 0.7), int(shade * 0.45)))
        y += h
    return img


def _photograph(paper, table, offset, angle, brightness, path):
    """Place the receipt on the table, rotated, and save it like a phone would.

    Returns the paper's corners (top-left, top-right, bottom-right,
    bottom-left) as fractions of the photo's size — the region OCR reports.
    """
    w, h = paper.size
    rotated = paper.convert("RGBA").rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    photo = table.copy()
    photo.paste(rotated, offset, rotated)
    photo = ImageEnhance.Brightness(photo).enhance(brightness)
    photo.save(path, quality=85)

    # PIL rotates counter-clockwise about the centre; expand keeps the centre centred
    t = math.radians(angle)
    cx, cy = offset[0] + rotated.width / 2, offset[1] + rotated.height / 2
    corners = []
    for x, y in ((0, 0), (w, 0), (w, h), (0, h)):
        dx, dy = x - w / 2, y - h / 2
        corners.append((
            (cx + dx * math.cos(t) + dy * math.sin(t)) / photo.width,
            (cy - dx * math.sin(t) + dy * math.cos(t)) / photo.height,
        ))
    return str(path), corners


def test_two_photos_of_one_receipt_match(tmp_path):
    paper = _receipt(1)
    a, region_a = _photograph(paper, _table(1), (120, 80), 4, 1.0, tmp_path / "a.jpg")
    b, region_b = _photograph(paper, _table(2), (420, 300), -5, 0.8, tmp_path / "b.jpg")

    distance = _bits(compute_image_hash(a, region_a)) - _bits(compute_image_hash(b, region_b))
    assert distance <= _DUPLICATE_THRESHOLD


def test_whole_photo_hash_misses_the_same_receipt(tmp_path):
    """Why the text region matters: hashing whole photos, the table dominates."""
    paper = _receipt(1)
    a, _ = _photograph(paper, _table(1), (120, 80), 4, 1.0, tmp_path / "a.jpg")
    b, _ = _photograph(paper, _table(2), (420, 300), -5, 0.8, tmp_path / "b.jpg")

    assert _bits(compute_image_hash(a)) - _bits(compute_image_hash(b)) > _DUPLICATE_THRESHOLD


def test_different_receipts_on_one_table_do_not_match(tmp_path):
    table = _table(1)
    a, region_a = _photograph(_receipt(1), table, (200, 150), 2, 1.0, tmp_path / "a.jpg")
    b, region_b = _photograph(_receipt(2), table, (200, 150), 2, 1.0, tmp_path / "b.jpg")

    distance = _bits(compute_image_hash(a, region_a)) - _bits(compute_image_hash(b, region_b))
    assert distance > _DUPLICATE_THRESHOLD


def test_region_past_the_image_edge_is_hashed(tmp_path):
    """Text reaching the edge of a scan pads the region past the image."""
    path = tmp_path / "scan.png"
    _receipt(3).save(path)
    region = [(-0.05, -0.02), (1.05, -0.02), (1.05, 1.02), (-0.05, 1.02)]
    result = compute_image_hash(str(path), region)
    assert result is not None and result.startswith(HASH_PREFIX)
