from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from assetflow.modules.reporting.api import book_value, months_elapsed

money = st.decimals(min_value=0, max_value=100000, places=2)


def test_months_elapsed_cases() -> None:
    assert months_elapsed(date(2026, 1, 15), date(2026, 1, 14)) == 0
    assert months_elapsed(date(2026, 1, 15), date(2026, 2, 14)) == 0
    assert months_elapsed(date(2026, 1, 15), date(2026, 2, 15)) == 1
    assert months_elapsed(date(2025, 12, 31), date(2026, 2, 28)) == 1
    assert months_elapsed(date(2026, 5, 1), date(2025, 1, 1)) == 0


def test_book_value_cases() -> None:
    cost, salvage = Decimal("1200"), Decimal("200")
    assert book_value(cost, salvage, 10, 0) == Decimal("1200.00")
    assert book_value(cost, salvage, 10, 5) == Decimal("700.00")
    assert book_value(cost, salvage, 10, 10) == Decimal("200.00")
    assert book_value(cost, salvage, 10, 99) == Decimal("200.00")  # floored at salvage


@given(
    cost=money,
    frac=st.decimals(min_value=0, max_value=1, places=2),
    life=st.integers(1, 120),
    months=st.integers(0, 200),
)
def test_book_value_is_bounded_and_monotonic(
    cost: Decimal, frac: Decimal, life: int, months: int
) -> None:
    salvage = (cost * frac).quantize(Decimal("0.01"))
    value = book_value(cost, salvage, life, months)
    assert salvage <= value <= cost
    assert book_value(cost, salvage, life, months + 1) <= value
