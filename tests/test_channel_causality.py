import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "functions"))

import historical_test
from price_action_historical import simulate_trade
from price_action_logic import _pivot_indices, find_first_channel, get_channel


class ChannelCausalityTests(unittest.TestCase):
    @staticmethod
    def channel_for_week(setup):
        return {
            "structure": "sideway_channel",
            "confirmation_time": setup["datetime"].iloc[1],
            "formation_time": setup["datetime"].iloc[2],
            "touches": [(setup["datetime"].iloc[1], "support", 100)],
            "x": setup["datetime"],
            "upper": np.full(len(setup), 105.0),
            "lower": np.full(len(setup), 95.0),
        }

    @staticmethod
    def weekly_candles():
        return pd.DataFrame({
            "datetime": pd.to_datetime([
                "2020-08-03 00:00", "2020-08-04 00:00", "2020-08-05 23:55",
                "2020-08-06 00:00", "2020-08-07 23:55",
            ]),
            "open": [100.0] * 5,
            "high": [101.0, 101.0, 101.0, 106.0, 101.0],
            "low": [99.0] * 5,
            "close": [100.0] * 5,
        })

    @staticmethod
    def horizontal_candles():
        prices = np.tile(np.r_[np.arange(100, 120), np.arange(120, 100, -1)], 5)
        return pd.DataFrame({
            "datetime": pd.date_range("2026-08-03", periods=len(prices), freq="5min"),
            "open": prices,
            "high": prices + 0.5,
            "low": prices - 0.5,
            "close": prices,
        })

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
        self.assert_causal_formation(self.horizontal_candles(), "sideway_channel")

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
        df = self.weekly_candles()
        extra = df.iloc[[-1]].copy()
        extra["datetime"] = pd.Timestamp("2020-08-07 23:59")
        df = pd.concat([df, extra], ignore_index=True)
        with patch.object(historical_test, "load_mt5_data", return_value=df):
            with patch.object(historical_test, "find_first_channel", side_effect=self.channel_for_week):
                with patch.object(historical_test, "simulate_trade", return_value=None) as simulate:
                    historical_test.run_backtest("GOLD", "m5", date(2020, 8, 3), date(2020, 8, 7))
        self.assertEqual(simulate.call_args.args[0]["datetime"].tolist(), self.weekly_candles()["datetime"].tolist())
        with self.assertRaises(ValueError):
            historical_test.run_backtest("GOLD", "w1", date(2020, 8, 3), date(2020, 8, 7))

    def test_first_channel_ignores_later_prices_and_charts_full_week(self):
        df = self.horizontal_candles()
        friday = df.iloc[[-1]].copy()
        friday["datetime"] = pd.Timestamp("2026-08-07 23:55")
        df = pd.concat([df, friday], ignore_index=True)
        formation = find_first_channel(df)["formation_time"]
        formation_index = df.index[df["datetime"] == formation][0]
        changed = df.copy()
        changed.loc[formation_index + 1:, ["open", "high", "low", "close"]] += 50
        reports = []
        for candles in (df, changed):
            with patch.object(historical_test, "load_mt5_data", return_value=candles):
                reports.append(historical_test.run_backtest(
                    "GOLD", "m5", date(2026, 8, 3), date(2026, 8, 7), collect_winner_charts=True,
                ))

        trades = [report["closed_trades"][0] for report in reports]
        self.assertEqual(trades[0]["entry_time"], formation)
        self.assertEqual(formation.dayofweek, 0)
        for field in ("entry_time", "entry", "direction", "target", "stop"):
            self.assertEqual(trades[0][field], trades[1][field])

        fig, ax = plt.subplots()
        try:
            with patch.object(ax, "vlines", wraps=ax.vlines) as vlines:
                with patch.object(ax, "axvspan", wraps=ax.axvspan) as spans:
                    historical_test._plot_trade(ax, reports[0]["trade_charts"][0], "GOLD", "m5", 1)
            self.assertLess(ax.get_xlim()[0], mdates.date2num(pd.Timestamp("2026-08-03")))
            self.assertAlmostEqual(ax.get_xlim()[1], mdates.date2num(pd.Timestamp("2026-08-08")))
            self.assertAlmostEqual(vlines.call_args_list[-1].args[0], mdates.date2num(pd.Timestamp("2026-08-07 23:00")))
            self.assertAlmostEqual(spans.call_args_list[1].args[1], mdates.date2num(formation + pd.Timedelta(minutes=5)))
        finally:
            plt.close(fig)

    def test_channel_can_form_in_a_partial_week(self):
        df = self.horizontal_candles()
        with patch.object(historical_test, "load_mt5_data", return_value=df):
            report = historical_test.run_backtest(
                "GOLD", "m5", date(2026, 8, 3), date(2026, 8, 3),
            )
        self.assertEqual(len(report["closed_trades"]), 1)
        self.assertEqual(report["closed_trades"][0]["entry_time"].dayofweek, 0)

    def test_h4_chart_uses_h1_history_and_shows_coarse_exit_interval(self):
        df = self.weekly_candles()
        df["datetime"] = pd.to_datetime([
            "2020-08-03 00:00", "2020-08-04 00:00", "2020-08-05 20:00",
            "2020-08-06 00:00", "2020-08-07 20:00",
        ])
        hourly = pd.DataFrame({
            "datetime": pd.to_datetime([
                "2020-08-03 00:00", "2020-08-04 00:00", "2020-08-05 20:00",
                "2020-08-05 21:00", "2020-08-05 22:00", "2020-08-05 23:00",
                "2020-08-06 00:00", "2020-08-06 01:00", "2020-08-07 23:00",
            ]),
            "open": [100.0] * 9,
            "high": [101.0] * 7 + [106.0, 101.0],
            "low": [99.0] * 9,
            "close": [100.0] * 9,
        })

        def load(symbol, timeframe, start, end):
            return hourly if timeframe == "h1" else df

        with patch.object(historical_test, "load_mt5_data", side_effect=load) as loader:
            with patch.object(historical_test, "find_first_channel", side_effect=self.channel_for_week):
                report = historical_test.run_backtest(
                    "GOLD", "h4", date(2020, 8, 3), date(2020, 8, 7), collect_winner_charts=True,
                )
        self.assertEqual([call.args[1] for call in loader.call_args_list], ["h4", "h1"])
        self.assertEqual(report["closed_trades"][0]["entry_time"], pd.Timestamp("2020-08-05 20:00"))
        fig, ax = plt.subplots()
        try:
            historical_test._plot_trade(ax, report["trade_charts"][0], "GOLD", "h4", 1)
            self.assertIn("Exit candle (H4)", ax.get_legend_handles_labels()[1])
            self.assertAlmostEqual(ax.get_xlim()[1], mdates.date2num(pd.Timestamp("2020-08-08")))
        finally:
            plt.close(fig)


if __name__ == "__main__":
    unittest.main()
