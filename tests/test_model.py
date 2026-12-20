import pytest

from ledger.model import money, stamp


def test_money():
    assert money("¥1,234.56") == 123456
    assert money(0.29) == 29
    for x in ("1.001", "-0.01", "", "NaN", "12,34", "Infinity"):
        with pytest.raises(ValueError):
            money(x)


def test_stamp():
    assert stamp("2026/1/1 10:03") == "2026-01-01 10:03:00"
