"""Uploads accept the photo formats phones and computers produce.

Anything that is not already PNG, JPEG or PDF is stored as an upright JPEG, so
OCR, duplicate hashing and the browser all read it.
"""
import io
import uuid

import pytest
from PIL import Image
from pillow_heif import register_heif_opener

from app import supabase_client
from app.models.membership import Membership
from app.models.tenant import Tenant
from tests.conftest import make_token

register_heif_opener()  # lets the tests *write* HEIC fixtures


@pytest.fixture
def stored(monkeypatch):
    """Capture what would be written to Storage."""
    saved: list[tuple[str, bytes, str]] = []

    async def _upload(path, data, content_type):
        saved.append((path, data, content_type))

    monkeypatch.setattr(supabase_client, "upload_object", _upload)
    return saved


async def _post(client, db_session, user_id, name, data):
    tenant = Tenant(name="AceCo", created_by_user_id=uuid.UUID(user_id))
    db_session.add(tenant)
    await db_session.flush()
    db_session.add(Membership(tenant_id=tenant.id, user_id=uuid.UUID(user_id), role="admin"))
    await db_session.commit()
    return await client.post(
        "/api/v1/receipts/upload",
        files={"file": (name, io.BytesIO(data), "application/octet-stream")},
        headers={"Authorization": f"Bearer {make_token(user_id)}", "X-Tenant-ID": str(tenant.id)},
    )


def _image(fmt: str, mode: str = "RGB", size=(40, 20), color="white", **save) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format=fmt, **save)
    return buf.getvalue()


@pytest.mark.parametrize("name, fmt", [
    ("IMG_0001.HEIC", "HEIF"),
    ("a.heif", "HEIF"),
    ("a.webp", "WEBP"),
    ("a.avif", "AVIF"),
    ("a.gif", "GIF"),
    ("a.bmp", "BMP"),
    ("a.tif", "TIFF"),
    ("a.tiff", "TIFF"),
])
async def test_other_photo_formats_are_stored_as_jpeg(client, db_session, user_a_id, stored, name, fmt):
    resp = await _post(client, db_session, user_a_id, name, _image(fmt))

    assert resp.status_code == 201, resp.text
    [(path, data, content_type)] = stored
    assert path.endswith(".jpg")
    assert content_type == "image/jpeg"
    assert Image.open(io.BytesIO(data)).format == "JPEG"


@pytest.mark.parametrize("name, fmt", [("a.png", "PNG"), ("a.jpg", "JPEG"), ("a.jfif", "JPEG")])
async def test_png_and_jpeg_are_stored_unchanged(client, db_session, user_a_id, stored, name, fmt):
    original = _image(fmt)

    resp = await _post(client, db_session, user_a_id, name, original)

    assert resp.status_code == 201, resp.text
    assert stored[0][1] == original


async def test_heic_named_as_jpg_is_converted(client, db_session, user_a_id, stored):
    resp = await _post(client, db_session, user_a_id, "photo.jpg", _image("HEIF"))

    assert resp.status_code == 201, resp.text
    assert Image.open(io.BytesIO(stored[0][1])).format == "JPEG"


async def test_camera_rotation_is_applied(client, db_session, user_a_id, stored):
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees to display
    resp = await _post(client, db_session, user_a_id, "a.webp",
                       _image("WEBP", size=(40, 20), exif=exif))

    assert resp.status_code == 201, resp.text
    assert Image.open(io.BytesIO(stored[0][1])).size == (20, 40)


async def test_transparent_background_becomes_white(client, db_session, user_a_id, stored):
    resp = await _post(client, db_session, user_a_id, "a.webp",
                       _image("WEBP", mode="RGBA", color=(0, 0, 0, 0), lossless=True))

    assert resp.status_code == 201, resp.text
    assert min(Image.open(io.BytesIO(stored[0][1])).getpixel((5, 5))) > 240


async def test_unreadable_photo_is_rejected(client, db_session, user_a_id, stored):
    resp = await _post(client, db_session, user_a_id, "a.heic", b"not a photo")

    assert resp.status_code == 400
    assert "could not be read" in resp.json()["detail"]
    assert stored == []


async def test_non_photo_is_rejected(client, db_session, user_a_id, stored):
    resp = await _post(client, db_session, user_a_id, "a.docx", b"PK")

    assert resp.status_code == 400
    assert stored == []
