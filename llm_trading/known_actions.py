"""Corporate actions we have confirmed independently of the vendor.

Tiingo has no spin-off field: it reports one either as a splitFactor or as a
divCash. Spin-offs must be listed here to be told apart from real splits and
dividends.
"""

from datetime import date

SPINOFFS: dict[str, dict[date, str]] = {
    "GE": {
        date(2019, 2, 26): "Wabtec",
        date(2023, 1, 4): "GE HealthCare",
        date(2024, 4, 2): "GE Vernova",
    },
    # A fund, not a company, but the same case: holders were paid in XLRE shares.
    "XLF": {date(2016, 9, 19): "XLRE"},
}

# New shares per old share. Used only by `llm-trading check`.
SPLITS: dict[str, dict[date, float]] = {
    "AAPL": {date(2020, 8, 31): 4},
    "NVDA": {date(2021, 7, 20): 4, date(2024, 6, 10): 10},
    "GE": {date(2021, 8, 2): 0.125},
    **{etf: {date(2025, 12, 5): 2} for etf in ("XLB", "XLE", "XLK", "XLU", "XLY")},
}
