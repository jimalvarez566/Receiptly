"""Draw a synthetic receipt's text as a picture of a printed receipt.

Photo 0 is a flat scan of the paper. Photo 1+ is the same paper photographed
again: tilted, on a table, in different light, as a resubmitted receipt
would be.
"""

import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

_MONO_FONTS = (
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Supplemental/Courier New.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
)


@lru_cache(maxsize=1)
def _font() -> ImageFont.ImageFont:
    for path in _MONO_FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, 17)
    return ImageFont.load_default(size=17)


def render(raw_text: str, photo: int = 0) -> Image.Image:
    lines = raw_text.splitlines()
    font = _font()
    width = 470
    paper = Image.new("RGB", (width, 48 + 26 * len(lines)), (250, 249, 245))
    draw = ImageDraw.Draw(paper)
    for i, line in enumerate(lines):
        # The store name is centred, the rest left-aligned like a till printout
        x = (width - draw.textlength(line, font=font)) / 2 if i == 0 else 24
        draw.text((x, 24 + 26 * i), line, fill=(30, 30, 30), font=font)
    if photo == 0:
        return paper

    r = random.Random(f"{raw_text}|{photo}")
    table = Image.new("RGB", (paper.width + 260, paper.height + 260), (92, 70, 52))
    tilted = paper.convert("RGBA").rotate(r.uniform(-6, 6), expand=True, resample=Image.Resampling.BICUBIC)
    table.paste(tilted, (r.randint(40, 200), r.randint(40, 200)), tilted)
    return ImageEnhance.Brightness(table).enhance(r.uniform(0.75, 1.1))
