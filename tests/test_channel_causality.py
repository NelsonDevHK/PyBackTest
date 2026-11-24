import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "functions"))

import historical_test
from price_action_historical import simulate_trade
from price_action_logic import _pivot_indices, find_first_channel, get_channel


class ChannelCausalityTests(unittest.TestCase):
    def test_pivot_detection_preserves_ties_and_missing_values(self):
        prices = pd.Series([0.0, 1.0, 1.0, 0.0, np.nan, 2.0, 0.0])
        self.assertEqual(_pivot_indices(prices, find_high=True, window=1), [1, 2, 5])
        self.assertEqual(_pivot_indices(prices, find_high=False, window=1), [3])

    def assert_causal_formation(self, df, expected_structure):
        channel = find_first_channel(df)
        self.assertEqual(channel["structure"], expected_structure)
        formation = channel["formation_time"]
        index = df.index[df["datetime"] == formation][0]
        self.assertEqual(get_channel(df.iloc[:index])["structure"], "no_channel")
        self.assertNotEqual(get_channel(df.iloc[:index + 1])["structure"], "no_channel")
        self.assertLess(channel["confirmation_time"], formation)

        trade = simulate_trade(df, channel)
        self.assertIsNotNone(trade)
        self.assertEqual(trade["entry_time"], formation)

        changed = df.copy()
        changed.loc[index + 1:, ["open", "high", "low", "close"]] += 500
        changed_channel = find_first_channel(changed)
        changed_trade = simulate_trade(changed, changed_channel)
        self.assertEqual(changed_channel["formation_time"], formation)
        self.assertEqual(changed_channel["confirmation_time"], channel["confirmation_time"])
        np.testing.assert_allclose(changed_channel["upper"][:index + 1], channel["upper"][:index + 1])
        np.testing.assert_allclose(changed_channel["lower"][:index + 1], channel["lower"][:index + 1])
        for field in ("entry_time", "entry", "direction", "target", "stop"):
            self.assertEqual(changed_trade[field], trade[field])

    def test_horizontal_channel_uses_only_available_candles(self):
        prices = np.tile(np.r_[np.arange(100, 120), np.arange(120, 100, -1)], 5)
        df = pd.DataFrame({
            "datetime": pd.date_range("2026-08-03", periods=len(prices), freq="5min"),
            "open": prices,
            "high": prices + 0.5,
            "low": prices - 0.5,
            "close": prices,
        })
        self.assert_causal_formation(df, "sideway_channel")

    def test_sloping_channel_can_form_on_friday(self):
        indices = np.arange(250)
        prices = 100 + 10 * np.sin(2 * np.pi * indices / 50) + 0.03 * indices
        df = pd.DataFrame({
            "datetime": pd.date_range("2026-08-07", periods=len(indices), freq="5min"),
            "open": prices,
            "high": prices + 0.5,
            "low": prices - 0.5,
            "close": prices,
        })
        self.assert_causal_formation(df, "ascending_channel")

    def test_entry_candle_does_not_trigger_stop_or_target(self):
        dates = pd.to_datetime(["2026-08-03 10:00", "2026-08-03 10:05"])
        df = pd.DataFrame({
            "datetime": dates, "open": [100, 100], "high": [110, 101],
            "low": [90, 99], "close": [100, 100],
        })
        channel = {
            "formation_time": dates[0], "confirmation_time": dates[0],
            "touches": [(dates[0], "support", 100)],
            "upper": np.array([105, 105]), "lower": np.array([95, 95]),
        }
        trade = simulate_trade(df, channel)
        self.assertEqual(trade["exit_reason"], "week_end_close")
        self.assertEqual(trade["exit_time"], dates[1])

    def test_invalid_target_is_not_recorded_as_a_win(self):
        dates = pd.to_datetime(["2026-08-03 10:00", "2026-08-03 10:05"])
        df = pd.DataFrame({
            "datetime": dates, "open": [100, 100], "high": [101, 101],
            "low": [99, 99], "close": [100, 100],
        })
        channel = {
            "formation_time": dates[0], "confirmation_time": dates[0],
            "touches": [(dates[0], "support", 100)],
            "upper": np.array([99, 99]), "lower": np.array([95, 95]),
        }
        self.assertIsNone(simulate_trade(df, channel))

    def test_weekly_backtest_excludes_unfinished_cutoff_bar(self):
        dates = pd.to_datetime(["2020-08-07 23:50", "2020-08-07 23:55", "2020-08-07 23:59"])
        df = pd.DataFrame({"datetime": dates})
        with patch.object(historical_test, "load_mt5_data", return_value=df):
            with patch.object(historical_test, "find_first_channel", return_value={"structure": "no_channel"}) as find:
                historical_test.run_backtest("GOLD", "m5", date(2020, 8, 3), date(2020, 8, 7))
        self.assertEqual(find.call_args.args[0]["datetime"].tolist(), list(dates[:2]))
        with self.assertRaises(ValueError):
            historical_test.run_backtest("GOLD", "w1", date(2020, 8, 3), date(2020, 8, 7))


if __name__ == "__main__":
    unittest.main()
