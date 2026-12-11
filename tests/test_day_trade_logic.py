import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "functions"))

from day_trade_logic import backtest_days
import day_trade_backtest
import fetch_mt5


def candles(*rows):
    return pd.DataFrame(rows, columns=["datetime", "open", "high", "low", "close"]).assign(
        datetime=lambda df: pd.to_datetime(df["datetime"])
    )


class DayTradeTests(unittest.TestCase):
    def setUp(self):
        self.history = [
            ("2026-01-05 10:00", 100, 110, 90, 100),
            ("2026-01-09 10:00", 100, 105, 95, 100),
        ]
        self.day = date(2026, 1, 12)

    def run_day(self, rows):
        return backtest_days(candles(*(self.history + rows)), self.day, self.day)

    def test_long_sweep_enters_at_close_and_exits_at_fixed_2r(self):
        report = self.run_day([
            ("2026-01-12 10:00", 97, 98, 94, 96),
            ("2026-01-12 10:05", 96, 101, 95, 100),
        ])
        trade = report["closed_trades"][0]
        self.assertEqual((trade["direction"], trade["entry"], trade["stop"], trade["target"]), ("long", 96, 93.5, 101))
        self.assertEqual(trade["exit_reason"], "target")
        self.assertEqual(trade["r_multiple"], 2)
        self.assertEqual([level.source for level in trade["swept_levels"]], ["previous_day"])

    def test_short_sweep_uses_history_level_and_stop_first(self):
        report = self.run_day([
            ("2026-01-12 10:00", 108, 111, 106, 109),
            ("2026-01-12 10:05", 109, 112, 103, 105),
        ])
        trade = report["closed_trades"][0]
        self.assertEqual(trade["direction"], "short")
        self.assertEqual(trade["stop"], 111.5)
        self.assertEqual(trade["target"], 104)
        self.assertEqual(trade["exit_reason"], "stop_and_target_same_candle_stop_first")
        self.assertEqual({level.source for level in trade["swept_levels"]}, {"daily_history", "previous_week"})
        self.assertEqual(trade["r_multiple"], -1)

    def test_double_sided_sweep_skipped_and_entry_candle_does_not_exit(self):
        report = self.run_day([
            ("2026-01-12 10:00", 100, 111, 89, 100),
            ("2026-01-12 10:05", 97, 105, 94, 96),
        ])
        trade = report["closed_trades"][0]
        self.assertEqual(trade["entry_time"], pd.Timestamp("2026-01-12 10:05"))
        self.assertEqual(trade["exit_reason"], "day_end_close")
        self.assertEqual(trade["result"], "breakeven")

    def test_fvg_is_metadata_and_need_not_match_sweep_direction(self):
        history = [
            ("2026-01-05 10:00", 100, 110, 90, 100),
            ("2026-01-09 10:00", 100, 103.5, 95, 100),
        ]
        df = candles(*(history + [
            ("2026-01-12 10:00", 99.5, 100, 99, 99.5),
            ("2026-01-12 10:05", 100, 101, 99.5, 100),
            ("2026-01-12 10:10", 102.5, 104, 102, 103),
        ]))
        trade = backtest_days(df, self.day, self.day)["closed_trades"][0]
        self.assertEqual(trade["direction"], "short")
        self.assertEqual((trade["fair_value_gap"].direction, trade["fair_value_gap"].lower, trade["fair_value_gap"].upper), ("bullish", 100, 102))

    def test_missing_bar_does_not_create_fvg(self):
        history = [
            ("2026-01-05 10:00", 100, 110, 90, 100),
            ("2026-01-09 10:00", 100, 103.5, 95, 100),
        ]
        df = candles(*(history + [
            ("2026-01-12 10:00", 99.5, 100, 99, 99.5),
            ("2026-01-12 10:05", 100, 101, 99.5, 100),
            ("2026-01-12 10:15", 102.5, 104, 102, 103),
        ]))
        trade = backtest_days(df, self.day, self.day)["closed_trades"][0]
        self.assertIsNone(trade["fair_value_gap"])

    def test_two_week_history_and_overlap_are_causal(self):
        df = candles(
            ("2026-01-05 10:00", 100, 112, 88, 100),
            ("2026-01-12 10:00", 100, 110, 90, 100),
            ("2026-01-19 10:00", 100, 108, 92, 100),
            ("2026-01-23 10:00", 100, 105, 95, 100),
            ("2026-01-26 10:00", 100, 109, 99, 107),
            ("2026-01-26 10:05", 107, 108, 106, 107),
        )
        day = date(2026, 1, 26)
        original = backtest_days(df, day, day)
        trade = original["closed_trades"][0]
        self.assertNotIn(date(2026, 1, 5), {level.day for level in original["days"][0]["levels"]})
        self.assertIn(date(2026, 1, 12), {level.day for level in trade["overlapping_levels"]})
        changed = df.copy()
        changed.loc[5, ["high", "low", "close"]] = [500, 1, 200]
        changed_trade = backtest_days(changed, day, day)["closed_trades"][0]
        for field in ("entry", "entry_time", "direction", "stop", "target", "swept_levels", "overlapping_levels"):
            self.assertEqual(trade[field], changed_trade[field])

    def test_missing_previous_week_is_reported_not_traded(self):
        df = candles(("2026-01-12 10:00", 100, 105, 95, 100), ("2026-01-13 10:00", 100, 106, 95, 100))
        report = backtest_days(df, date(2026, 1, 13), date(2026, 1, 13))
        self.assertEqual(report["days"][0]["status"], "missing_history")
        self.assertEqual(report["closed_trades"], [])

    def test_command_loads_warmup_and_prints_trade(self):
        df = candles(*(self.history + [
            ("2026-01-12 10:00", 97, 98, 94, 96),
            ("2026-01-12 10:05", 96, 101, 95, 100),
        ]))
        with patch.object(day_trade_backtest, "connect_to_mt5"), \
             patch.object(day_trade_backtest.mt5, "shutdown"), \
             patch.object(day_trade_backtest, "load_mt5_data", return_value=df) as load, \
             patch("builtins.print") as output:
            day_trade_backtest.main(["--start-date", "2026-01-12", "--end-date", "2026-01-12"])
        load.assert_called_once_with("GOLD", "m5", date(2025, 12, 22), self.day)
        printed = "\n".join(str(call.args[0]) for call in output.call_args_list)
        self.assertIn("long 96.00", printed)
        self.assertIn("Closed trades: 1", printed)

    def test_mt5_loader_filters_and_sorts_in_utc(self):
        rates = [
            {"time": int(pd.Timestamp("2026-01-13", tz="UTC").timestamp()), "close": 102},
            {"time": int(pd.Timestamp("2026-01-12 10:05", tz="UTC").timestamp()), "close": 101},
            {"time": int(pd.Timestamp("2026-01-12 10:00", tz="UTC").timestamp()), "close": 100},
        ]
        with patch.object(fetch_mt5.mt5, "symbol_select", return_value=True) as select, \
             patch.object(fetch_mt5.mt5, "copy_rates_range", return_value=rates):
            df = fetch_mt5.load_mt5_data(" gold ", "m5", self.day, self.day)
        select.assert_called_once_with("GOLD", True)
        self.assertEqual(df["datetime"].tolist(), list(pd.to_datetime(["2026-01-12 10:00", "2026-01-12 10:05"])))
        self.assertEqual(df["close"].tolist(), [100, 101])


if __name__ == "__main__":
    unittest.main()
