"""Text helpers for comparing OCR output, which varies in case, accents,
spacing and punctuation between two photos of the same receipt."""

import re
import unicodedata

# h:mm or hh:mm, optionally :ss. No word boundaries: OCR often runs the time
# into the date before it ("08-Dec-202610:36:37A").
_TIME = re.compile(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?")


def normalize(text: str) -> str:
    """Lowercase ASCII words separated by single spaces ("Café's #1" -> "cafe s 1")."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", ascii_text.lower()).split())


def printed_times(text: str) -> set[str]:
    """Times of day printed in ``text``, as "H:MM", plus "H:MM:SS" when seconds are printed.

    A two-digit "hour" that can't be one ("61:36", from "2026" run into
    "1:36") is retried from its second digit.
    """
    times: set[str] = set()
    pos = 0
    while match := _TIME.search(text, pos):
        hour = int(match.group(1))
        if hour > 23:
            pos = match.start() + 1
            continue
        hh_mm = f"{hour}:{match.group(2)}"
        times.add(hh_mm)
        if match.group(3):
            times.add(f"{hh_mm}:{match.group(3)}")
        pos = match.end()
    return times
