import unittest
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

from emotion_index.domain.holidays import (
    CN_MAKEUP_WEEKENDS_BY_YEAR,
    CN_MARKET_HOLIDAYS_BY_YEAR,
    DEEPSEEK_HOLIDAYS_BY_YEAR,
    DEFAULT_CN_MARKET_HOLIDAYS,
    DEFAULT_DEEPSEEK_HOLIDAYS,
    DEFAULT_US_MARKET_HOLIDAYS,
    US_MARKET_HOLIDAYS_BY_YEAR,
    is_market_trading_day,
    parse_holiday_dates,
)
from emotion_index.domain.market import Market
from emotion_index.integrations.capture import market_timezone, scheduled_session_date
from emotion_index.integrations.deepseek_client import BEIJING, DeepSeekClient, PeakHoursError

EXPECTED_CN_2027_HOLIDAYS = frozenset(date.fromisoformat(value) for value in (
    "2027-01-01",
    "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12",
    "2027-04-05",
    "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09",
    "2027-09-15",
    "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
))
EXPECTED_CN_2027_MAKEUP_WEEKENDS = frozenset(date.fromisoformat(value) for value in (
    "2027-01-31", "2027-02-14", "2027-05-08", "2027-09-26", "2027-10-09",
))
EXPECTED_US_2027_HOLIDAYS = frozenset(date.fromisoformat(value) for value in (
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
))


def _all_days(year: int) -> list[date]:
    start = date(year, 1, 1)
    return [start + timedelta(days=offset) for offset in range((date(year + 1, 1, 1) - start).days)]


def _next_trading_day(market: Market, day: date) -> date:
    candidate = day + timedelta(days=1)
    while not is_market_trading_day(market, candidate):
        candidate += timedelta(days=1)
    return candidate


def _local_midday_utc(market: Market, day: date) -> datetime:
    return datetime.combine(day, time(12, 0), market_timezone(market)).astimezone(timezone.utc)


class BuiltinHolidaysTests(unittest.TestCase):
    def test_cn_2027_holidays_makeup_weekends_total_days_and_year_rollover(self):
        self.assertEqual(CN_MARKET_HOLIDAYS_BY_YEAR[2027], EXPECTED_CN_2027_HOLIDAYS)
        self.assertEqual(len(EXPECTED_CN_2027_HOLIDAYS), 18)
        self.assertTrue(all(day.weekday() < 5 for day in EXPECTED_CN_2027_HOLIDAYS))

        self.assertEqual(CN_MAKEUP_WEEKENDS_BY_YEAR[2027], EXPECTED_CN_2027_MAKEUP_WEEKENDS)
        self.assertEqual(len(EXPECTED_CN_2027_MAKEUP_WEEKENDS), 5)
        self.assertTrue(all(day.weekday() >= 5 for day in EXPECTED_CN_2027_MAKEUP_WEEKENDS))
        for makeup in EXPECTED_CN_2027_MAKEUP_WEEKENDS:
            self.assertFalse(is_market_trading_day(Market.CN, makeup))

        trading_days = [day for day in _all_days(2027) if is_market_trading_day(Market.CN, day)]
        self.assertEqual(len(trading_days), 243)
        self.assertEqual(trading_days[0], date(2027, 1, 4))
        self.assertEqual(trading_days[-1], date(2027, 12, 31))

        # 完整国办放假区间内全部日期均非交易日
        for start_s, end_s in (
            ("2027-01-01", "2027-01-03"), ("2027-02-05", "2027-02-13"), ("2027-04-03", "2027-04-05"),
            ("2027-05-01", "2027-05-05"), ("2027-06-09", "2027-06-09"), ("2027-09-15", "2027-09-15"),
            ("2027-10-01", "2027-10-07"),
        ):
            cur, end = date.fromisoformat(start_s), date.fromisoformat(end_s)
            while cur <= end:
                self.assertFalse(is_market_trading_day(Market.CN, cur), cur.isoformat())
                cur += timedelta(days=1)

        # 跨年 2026-12-31 -> 2027-01-04
        self.assertTrue(is_market_trading_day(Market.CN, date(2026, 12, 31)))
        self.assertEqual(_next_trading_day(Market.CN, date(2026, 12, 31)), date(2027, 1, 4))
        self.assertTrue(DEFAULT_CN_MARKET_HOLIDAYS >= EXPECTED_CN_2027_HOLIDAYS)

    def test_us_2027_holidays_new_years_eve_open_and_year_rollover(self):
        self.assertEqual(US_MARKET_HOLIDAYS_BY_YEAR[2027], EXPECTED_US_2027_HOLIDAYS)
        self.assertEqual(len(EXPECTED_US_2027_HOLIDAYS), 10)
        self.assertTrue(all(day.weekday() < 5 for day in EXPECTED_US_2027_HOLIDAYS))
        for holiday in EXPECTED_US_2027_HOLIDAYS:
            self.assertFalse(is_market_trading_day(Market.US, holiday))

        trading_days = [day for day in _all_days(2027) if is_market_trading_day(Market.US, day)]
        self.assertEqual(len(trading_days), 251)
        self.assertEqual(trading_days[0], date(2027, 1, 4))
        self.assertIn(date(2027, 12, 31), trading_days)
        self.assertTrue(is_market_trading_day(Market.US, date(2027, 12, 31)))

        # 跨年 2026-12-31 -> 2027-01-04
        self.assertTrue(is_market_trading_day(Market.US, date(2026, 12, 31)))
        self.assertEqual(_next_trading_day(Market.US, date(2026, 12, 31)), date(2027, 1, 4))
        self.assertTrue(DEFAULT_US_MARKET_HOLIDAYS >= EXPECTED_US_2027_HOLIDAYS)

    def test_scheduled_session_date_uses_builtin_table_and_unions_env_extras(self):
        with patch.dict("os.environ", {"EMOTION_INDEX_CN_MARKET_HOLIDAYS": "", "EMOTION_INDEX_US_MARKET_HOLIDAYS": ""}):
            for market, closed_day, open_day in (
                (Market.CN, date(2027, 1, 1), date(2027, 1, 4)),
                (Market.CN, date(2027, 2, 5), date(2027, 2, 15)),
                (Market.CN, date(2027, 5, 8), date(2027, 5, 6)),
                (Market.US, date(2027, 1, 1), date(2027, 1, 4)),
                (Market.US, date(2027, 6, 18), date(2027, 6, 21)),
                (Market.US, date(2027, 12, 24), date(2027, 12, 31)),
            ):
                with self.subTest(market=market, closed=closed_day, open=open_day):
                    with patch("emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(market, closed_day)):
                        self.assertIsNone(scheduled_session_date(market))
                    with patch("emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(market, open_day)):
                        self.assertEqual(scheduled_session_date(market), open_day)

        # 环境变量额外日期与内置表取并集，不屏蔽 2027 内置休市日
        with patch.dict("os.environ", {"EMOTION_INDEX_US_MARKET_HOLIDAYS": "2026-12-25, 2027-04-01"}):
            for closed_day in (date(2026, 12, 25), date(2027, 1, 1), date(2027, 4, 1), date(2027, 12, 24)):
                with patch("emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(Market.US, closed_day)):
                    self.assertIsNone(scheduled_session_date(Market.US))
            with patch("emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(Market.US, date(2027, 12, 31))):
                self.assertEqual(scheduled_session_date(Market.US), date(2027, 12, 31))

        # 显式传入 holidays 参数用于隔离覆盖
        with patch("emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(Market.CN, date(2027, 1, 1))):
            self.assertEqual(scheduled_session_date(Market.CN, holidays=frozenset()), date(2027, 1, 1))

        # 非法环境变量报错
        with patch.dict("os.environ", {"EMOTION_INDEX_CN_MARKET_HOLIDAYS": "not-a-date"}), patch(
            "emotion_index.integrations.capture.utc_now", return_value=_local_midday_utc(Market.CN, date(2027, 1, 4)),
        ), self.assertRaisesRegex(ValueError, "EMOTION_INDEX_CN_MARKET_HOLIDAYS"):
            scheduled_session_date(Market.CN)

    def test_deepseek_2027_builtin_holidays_and_env_union(self):
        self.assertEqual(DEEPSEEK_HOLIDAYS_BY_YEAR[2027], EXPECTED_CN_2027_HOLIDAYS)
        self.assertEqual(DEFAULT_DEEPSEEK_HOLIDAYS, EXPECTED_CN_2027_HOLIDAYS)

        with patch.dict("os.environ", {"EMOTION_INDEX_DEEPSEEK_HOLIDAYS": ""}):
            client = DeepSeekClient(clock=lambda: datetime(2027, 1, 1, 10, 0, tzinfo=BEIJING))
            self.assertEqual(client.request_day(), date(2027, 1, 1))
            for day in EXPECTED_CN_2027_HOLIDAYS | EXPECTED_CN_2027_MAKEUP_WEEKENDS:
                with self.subTest(off_peak_day=day):
                    holiday_client = DeepSeekClient(clock=lambda d=day: datetime(d.year, d.month, d.day, 10, 0, tzinfo=BEIJING))
                    self.assertEqual(holiday_client.request_day(), day)
            # 非节假日工作日高峰仍被拦截（包括 2027-01-04 与 2027-12-31）
            for peak_day in (date(2026, 12, 31), date(2027, 1, 4), date(2027, 12, 31)):
                with self.subTest(peak_day=peak_day):
                    peak_client = DeepSeekClient(clock=lambda d=peak_day: datetime(d.year, d.month, d.day, 10, 0, tzinfo=BEIJING))
                    with self.assertRaises(PeakHoursError):
                        peak_client.request_day()

        # 环境变量额外日期与内置表取并集，不屏蔽 2027 内置节假日
        with patch.dict("os.environ", {"EMOTION_INDEX_DEEPSEEK_HOLIDAYS": "2026-11-30, 2027-03-01"}):
            client = DeepSeekClient(clock=lambda: datetime(2027, 1, 1, 10, 0, tzinfo=BEIJING))
            self.assertTrue(EXPECTED_CN_2027_HOLIDAYS.issubset(client.holidays))
            self.assertIn(date(2026, 11, 30), client.holidays)
            self.assertIn(date(2027, 3, 1), client.holidays)
            self.assertEqual(client.request_day(), date(2027, 1, 1))

        # 显式传入 holidays=frozenset() 仍精确覆盖（隔离单测）
        override = DeepSeekClient(
            clock=lambda: datetime(2027, 1, 1, 10, 0, tzinfo=BEIJING), holidays=frozenset(),
        )
        with self.assertRaises(PeakHoursError):
            override.request_day()

        with self.assertRaisesRegex(ValueError, "EMOTION_INDEX_DEEPSEEK_HOLIDAYS"):
            parse_holiday_dates("2027/01/01", "EMOTION_INDEX_DEEPSEEK_HOLIDAYS")


if __name__ == "__main__":
    unittest.main()
