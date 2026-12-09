"""Text helpers used to compare OCR output from two photos of a receipt."""
from datetime import date

import pytest

from app.services.ocr.common import _parse_date_time
from app.utils.text import normalize, printed_times


def test_normalize_drops_case_accents_and_punctuation():
    assert normalize("CAFÉ") == normalize("Cafe") == "cafe"
    assert normalize("Café's #1") == "cafe s 1"


@pytest.mark.parametrize("text, expected", [
    ("08-Dec-2026 10:36:37A", {"10:36", "10:36:37"}),
    ("08-Dec-202610:36:37A", {"10:36", "10:36:37"}),   # OCR ran the time into the year
    ("05/12/2026    02:34 PM", {"2:34"}),
    ("20261:36", {"1:36"}),                           # '61' isn't an hour; retry from '1'
    ("Table 12  Guests 2", set()),
    ("TOTAL 3.60", set()),
])
def test_printed_times(text, expected):
    assert printed_times(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("08-Dec-2026 10:36:37A", date(2026, 12, 8)),
    ("08-Dec-202610:36:37A", date(2026, 12, 8)),
    ("8 Dec 2026", date(2026, 12, 8)),
    ("08DEC26 14:02", date(2026, 12, 8)),
    ("3 September 2025", date(2025, 9, 3)),
    # formats that already worked
    ("05/12/2026 02:34 PM", date(2026, 5, 12)),
    ("2026-12-07", date(2026, 12, 7)),
    ("Dec 8, 2026", date(2026, 12, 8)),
])
def test_dates(text, expected):
    assert _parse_date_time(text)[0] == expected


def test_day_month_year_ignores_impossible_dates():
    assert _parse_date_time("31-Feb-2026")[0] is None
