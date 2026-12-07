from decimal import Decimal

import pytest

from app.services.ocr.common import _parse_total


@pytest.mark.parametrize("subtotal", ["Subtotal", "SUBTOTAL:", "Sub Total", "Sub-total"])
def test_total_is_not_the_subtotal(subtotal):
    text = f"Burger $14.50\n{subtotal} $14.50\nTax $1.12\nTOTAL $15.62"
    assert _parse_total(text) == Decimal("15.62")


@pytest.mark.parametrize("label", ["Total", "TOTAL:", "Grand Total", "Amount Due", "Balance Due"])
def test_total_labels_still_match(label):
    assert _parse_total(f"Subtotal 10.00\n{label} $10.78\nCash 20.00") == Decimal("10.78")
