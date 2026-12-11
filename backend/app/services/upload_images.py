"""Turn uploaded photos into a format the rest of the app can read.

PDF, PNG and JPEG are kept byte for byte. Other photo formats (HEIC from
iPhones, WebP, AVIF, GIF, BMP, TIFF) become an upright JPEG: OCR and hashing
work on it, and every browser can show it, which is not true of HEIC or TIFF.
"""
import io

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

PHOTO_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".jfif",
    ".heic", ".heif", ".webp", ".avif", ".gif", ".bmp", ".tif", ".tiff",
}
ALLOWED_EXTENSIONS = PHOTO_EXTENSIONS | {".pdf"}

_KEPT_AS_IS = {"PNG": ".png", "JPEG": ".jpg", "MPO": ".jpg"}  # MPO: multi-picture JPEG
_NAMED_AS_KEPT = {".png", ".jpg", ".jpeg", ".jfif"}


class UnreadableImage(ValueError):
    """The file claims to be a photo but cannot be decoded."""


def normalize_upload(contents: bytes, ext: str) -> tuple[bytes, str]:
    """Return the bytes to store and their extension (``.pdf``, ``.png`` or ``.jpg``)."""
    if ext == ".pdf":
        return contents, ext

    try:
        image = Image.open(io.BytesIO(contents))  # reads the header, goes by content
        if image.format in _KEPT_AS_IS:
            return contents, _KEPT_AS_IS[image.format]
        return _to_jpeg(image), ".jpg"
    except Exception as exc:
        if ext in _NAMED_AS_KEPT:
            # A damaged PNG/JPEG is still stored for a reviewer; OCR reads nothing.
            return contents, ".png" if ext == ".png" else ".jpg"
        raise UnreadableImage(ext) from exc


def _to_jpeg(image: Image.Image) -> bytes:
    """First frame, turned the way the camera held it, on a white background."""
    upright = ImageOps.exif_transpose(image).convert("RGBA")
    canvas = Image.new("RGB", upright.size, "white")
    canvas.paste(upright, mask=upright.getchannel("A"))
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=92)
    return buf.getvalue()
