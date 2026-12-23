"""Built-in annual market closure and DeepSeek statutory holiday calendars.

Maintenance guide:
When official holiday schedules for a new year are announced, append the new
year entry to the corresponding ``*_BY_YEAR`` mapping below. Only weekday
closures belong in the market and DeepSeek holiday sets (weekends are already
treated as closed by market checks and as off-peak discount days by DeepSeek).

Official sources for 2027:
- CN & DeepSeek: 《国务院办公厅关于 2027 年部分节假日安排的通知》
  （国办发明电〔2026〕10号），及沪深北交易所「法定节假日 + 逢周末必休、
  调休工作日不复市」规则。
- US: NYSE / NASDAQ 2027 official full-day market holiday schedule.
  Note: 2027-12-31 (Friday) is a regular trading day (2028-01-01 falls on Saturday).
"""

from __future__ import annotations

from datetime import date
from types import MappingProxyType

from emotion_index.domain.market import Market


def _dates(*iso_days: str) -> frozenset[date]:
    return frozenset(date.fromisoformat(value) for value in iso_days)


def _flatten(by_year: MappingProxyType[int, frozenset[date]]) -> frozenset[date]:
    merged: set[date] = set()
    for days in by_year.values():
        merged.update(days)
    return frozenset(merged)


CN_MARKET_HOLIDAYS_BY_YEAR: MappingProxyType[int, frozenset[date]] = MappingProxyType({
    2027: _dates(
        # 元旦 (1 天)
        "2027-01-01",
        # 春节，含除夕 (6 个工作日；完整放假区间 02-05 ~ 02-13)
        "2027-02-05",
        "2027-02-08",
        "2027-02-09",
        "2027-02-10",
        "2027-02-11",
        "2027-02-12",
        # 清明节 (1 个工作日；完整放假区间 04-03 ~ 04-05)
        "2027-04-05",
        # 劳动节 (3 个工作日；完整放假区间 05-01 ~ 05-05)
        "2027-05-03",
        "2027-05-04",
        "2027-05-05",
        # 端午节 (1 天)
        "2027-06-09",
        # 中秋节 (1 天)
        "2027-09-15",
        # 国庆节 (5 个工作日；完整放假区间 10-01 ~ 10-07)
        "2027-10-01",
        "2027-10-04",
        "2027-10-05",
        "2027-10-06",
        "2027-10-07",
    ),
})

# 国办调休上班周末：A 股照常休市，DeepSeek 周末天然按谷值 5 折放行。
CN_MAKEUP_WEEKENDS_BY_YEAR: MappingProxyType[int, frozenset[date]] = MappingProxyType({
    2027: _dates(
        "2027-01-31",  # 周日
        "2027-02-14",  # 周日
        "2027-05-08",  # 周六
        "2027-09-26",  # 周日
        "2027-10-09",  # 周六
    ),
})

US_MARKET_HOLIDAYS_BY_YEAR: MappingProxyType[int, frozenset[date]] = MappingProxyType({
    2027: _dates(
        "2027-01-01",  # New Year's Day
        "2027-01-18",  # Martin Luther King, Jr. Day
        "2027-02-15",  # Washington's Birthday / Presidents' Day
        "2027-03-26",  # Good Friday
        "2027-05-31",  # Memorial Day
        "2027-06-18",  # Juneteenth Observed
        "2027-07-05",  # Independence Day Observed
        "2027-09-06",  # Labor Day
        "2027-11-25",  # Thanksgiving Day
        "2027-12-24",  # Christmas Day Observed
    ),
})

# DeepSeek 谷值 5 折门禁的中国法定节假日工作日集合（周末天然放行，不受调休影响）。
DEEPSEEK_HOLIDAYS_BY_YEAR: MappingProxyType[int, frozenset[date]] = MappingProxyType({
    2027: CN_MARKET_HOLIDAYS_BY_YEAR[2027],
})

DEFAULT_CN_MARKET_HOLIDAYS: frozenset[date] = _flatten(CN_MARKET_HOLIDAYS_BY_YEAR)
DEFAULT_US_MARKET_HOLIDAYS: frozenset[date] = _flatten(US_MARKET_HOLIDAYS_BY_YEAR)
DEFAULT_DEEPSEEK_HOLIDAYS: frozenset[date] = _flatten(DEEPSEEK_HOLIDAYS_BY_YEAR)


def default_market_holidays(market: Market) -> frozenset[date]:
    """Return built-in full-day weekday closures for the given market."""
    if market is Market.CN:
        return DEFAULT_CN_MARKET_HOLIDAYS
    if market is Market.US:
        return DEFAULT_US_MARKET_HOLIDAYS
    raise ValueError(f"unsupported market: {market}")


def default_deepseek_holidays() -> frozenset[date]:
    """Return built-in statutory weekday holidays eligible for DeepSeek off-peak pricing."""
    return DEFAULT_DEEPSEEK_HOLIDAYS


def parse_holiday_dates(configured: str, env_name: str) -> frozenset[date]:
    """Parse comma-separated ISO dates from an environment variable."""
    try:
        return frozenset(date.fromisoformat(part.strip()) for part in configured.split(",") if part.strip())
    except ValueError:
        raise ValueError(f"{env_name} 必须是逗号分隔的 ISO 日期。") from None


def is_market_trading_day(
    market: Market, day: date, *, extra_holidays: frozenset[date] = frozenset(),
    holidays: frozenset[date] | None = None,
) -> bool:
    """Check whether ``day`` is a scheduled trading day for ``market``.

    If ``holidays`` is explicitly passed, it replaces the built-in set.
    Otherwise, ``extra_holidays`` are unioned onto the built-in annual table.
    """
    effective = holidays if holidays is not None else default_market_holidays(market) | extra_holidays
    return day.weekday() < 5 and day not in effective
