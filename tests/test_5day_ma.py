"""5일 평균 종가(리버스 별값): 야후 일봉이 비면 KIS 일봉으로 계산하는지 확인. 실행: python -m unittest tests.test_5day_ma"""
import datetime
import os
import sys
import unittest
from unittest import mock

import pandas as pd
import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker as broker_module

NY = pytz.timezone('America/New_York')
NAN = float('nan')
CLOSES = [('2026-12-15', 30.14), ('2026-12-16', 35.96), ('2026-12-17', 45.10), ('2026-12-18', 45.27),
          ('2026-12-21', 44.24), ('2026-12-22', 38.13)]
EXPECTED = (35.96 + 45.10 + 45.27 + 44.24 + 38.13) / 5  # 41.74


class FiveDayAverageTest(unittest.TestCase):
    def run_ma(self, yahoo, kis=CLOSES, at=(2026, 12, 23, 4, 5)):
        b = object.__new__(broker_module.KoreaInvestmentBroker)
        b._get_exchange_code = lambda *a, **k: 'AMS'
        rows = [{'xymd': d.replace('-', ''), 'clos': str(c)} for d, c in reversed(kis)]
        b._call_api = mock.Mock(return_value={'rt_cd': '0', 'output2': rows})
        now = NY.localize(datetime.datetime(*at))

        class FakeDatetime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        ticker = mock.Mock()
        if isinstance(yahoo, Exception):
            ticker.history.side_effect = yahoo
        else:
            index = pd.DatetimeIndex([pd.Timestamp(d, tz='America/New_York') for d, _ in yahoo])
            ticker.history.return_value = pd.DataFrame({'Close': [c for _, c in yahoo]}, index=index)
        with mock.patch.object(broker_module.datetime, 'datetime', FakeDatetime), \
                mock.patch.object(broker_module.yf, 'Ticker', return_value=ticker):
            return b.get_5day_ma('SOXL'), b._call_api.called

    def test_complete_yahoo_is_used(self):
        ma, kis = self.run_ma(CLOSES)
        self.assertAlmostEqual(ma, EXPECTED)
        self.assertFalse(kis)

    def test_empty_close_falls_back_to_kis(self):
        ma, kis = self.run_ma(CLOSES[:-1] + [('2026-12-22', NAN)])
        self.assertAlmostEqual(ma, EXPECTED)
        self.assertEqual(round(ma, 2), 41.74)
        self.assertTrue(kis)

    def test_missing_day_or_error_falls_back_to_kis(self):
        for yahoo in (CLOSES[:-1], [], RuntimeError('timeout')):
            ma, kis = self.run_ma(yahoo)
            self.assertAlmostEqual(ma, EXPECTED)
            self.assertTrue(kis)

    def test_todays_unfinished_candle_is_ignored(self):
        today = [('2026-12-23', 37.36)]
        self.assertAlmostEqual(self.run_ma(CLOSES + today)[0], EXPECTED)
        self.assertAlmostEqual(self.run_ma([], CLOSES + today)[0], EXPECTED)

    def test_after_close_includes_today(self):
        ma, _ = self.run_ma(CLOSES + [('2026-12-23', 37.36)], at=(2026, 12, 23, 16, 5))
        self.assertAlmostEqual(ma, (45.10 + 45.27 + 44.24 + 38.13 + 37.36) / 5)

    def test_monday_uses_friday(self):
        ma, kis = self.run_ma(CLOSES[:4], kis=[('2026-12-14', 30.71)] + CLOSES[:4],
                              at=(2026, 12, 21, 4, 5))
        self.assertAlmostEqual(ma, (30.71 + 30.14 + 35.96 + 45.10 + 45.27) / 5)
        self.assertTrue(kis)

    def test_both_sources_incomplete_returns_zero(self):
        self.assertEqual(self.run_ma([], CLOSES[:3])[0], 0.0)


if __name__ == '__main__':
    unittest.main()
