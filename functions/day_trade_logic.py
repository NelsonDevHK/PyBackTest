"""Causal M5 liquidity-sweep day-trading rules."""

from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite

import pandas as pd


@dataclass(frozen=True)
class LiquidityLevel:
    day: date
    side: str
    price: float
    source: str


@dataclass(frozen=True)
class FairValueGap:
    direction: str
    lower: float
    upper: float
    time: pd.Timestamp


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _fair_value_gap(candles: list) -> FairValueGap | None:
    if len(candles) < 3:
        return None
    first, middle, last = candles[-3:]
    if middle.datetime - first.datetime != timedelta(minutes=5) or last.datetime - middle.datetime != timedelta(minutes=5):
        return None
    if last.low > first.high:
        return FairValueGap("bullish", float(first.high), float(last.low), last.datetime)
    if last.high < first.low:
        return FairValueGap("bearish", float(last.high), float(first.low), last.datetime)
    return None


def _levels_for_day(
    day: date,
    daily_history: list[tuple[date, float, float]],
    weekly_history: dict[date, tuple[float, float]],
) -> list[LiquidityLevel]:
    recent = [item for item in daily_history if day - timedelta(days=14) <= item[0] < day]
    previous_day = daily_history[-1][0] if daily_history else None
    levels = []
    for level_day, high, low in recent:
        source = "previous_day" if level_day == previous_day else "daily_history"
        levels.extend((
            LiquidityLevel(level_day, "high", high, source),
            LiquidityLevel(level_day, "low", low, source),
        ))
    if daily_history and not any(level.day == previous_day for level in levels):
        level_day, high, low = daily_history[-1]
        levels.extend((
            LiquidityLevel(level_day, "high", high, "previous_day"),
            LiquidityLevel(level_day, "low", low, "previous_day"),
        ))

    previous_week = _week_start(day) - timedelta(days=7)
    if previous_week in weekly_history:
        high, low = weekly_history[previous_week]
        levels.extend((
            LiquidityLevel(previous_week, "high", high, "previous_week"),
            LiquidityLevel(previous_week, "low", low, "previous_week"),
        ))
    return levels


def _entry_signal(candle, levels: list[LiquidityLevel]) -> tuple[str, list[LiquidityLevel]] | None:
    swept_highs = [
        level for level in levels
        if level.side == "high" and candle.high > level.price and candle.close < level.price
    ]
    swept_lows = [
        level for level in levels
        if level.side == "low" and candle.low < level.price and candle.close > level.price
    ]
    if bool(swept_highs) == bool(swept_lows):
        return None
    return ("short", swept_highs) if swept_highs else ("long", swept_lows)


def _close_trade(trade: dict, candle, price: float, reason: str) -> None:
    profit = price - trade["entry"] if trade["direction"] == "long" else trade["entry"] - price
    trade.update({
        "exit_time": candle.datetime,
        "exit": price,
        "exit_reason": reason,
        "profit": profit,
        "r_multiple": profit / abs(trade["entry"] - trade["stop"]),
        "result": "win" if profit > 0 else "loss" if profit < 0 else "breakeven",
    })


def backtest_days(
    df: pd.DataFrame,
    start_date: date,
    end_date: date,
    stop_buffer: float = 0.5,
    reward_risk: float = 2.0,
    overlap_tolerance: float = 3.0,
) -> dict:
    """Run one-pass daily simulations using completed UTC M5 candles.

    Include at least the preceding two weeks of candles in df for warm-up.
    """
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    if not isfinite(stop_buffer) or stop_buffer < 0:
        raise ValueError("stop_buffer must be finite and non-negative")
    if not isfinite(reward_risk) or reward_risk <= 0:
        raise ValueError("reward_risk must be finite and positive")
    if not isfinite(overlap_tolerance) or overlap_tolerance < 0:
        raise ValueError("overlap_tolerance must be finite and non-negative")

    required = {"datetime", "open", "high", "low", "close"}
    if not required.issubset(df.columns):
        raise ValueError(f"Missing candle columns: {sorted(required - set(df.columns))}")
    if df[list(required)].isna().any().any():
        raise ValueError("Candle data must not contain missing values")
    if not df["datetime"].is_monotonic_increasing or df["datetime"].duplicated().any():
        raise ValueError("Candles must have unique timestamps in chronological order")
    if isinstance(df["datetime"].dtype, pd.DatetimeTZDtype):
        raise ValueError("Candle timestamps must be timezone-naive UTC")

    report = {"days": [], "closed_trades": []}
    daily_history: list[tuple[date, float, float]] = []
    weekly_history: dict[date, tuple[float, float]] = {}
    weekdays = df[df["datetime"].dt.dayofweek < 5]

    for day, candles in weekdays.groupby(weekdays["datetime"].dt.date, sort=True):
        if day > end_date:
            break
        levels = _levels_for_day(day, daily_history, weekly_history)
        if start_date <= day <= end_date:
            day_report = {"date": day, "levels": levels, "status": "no_entry"}
            has_previous_day = any(level.source == "previous_day" for level in levels)
            has_previous_week = any(level.source == "previous_week" for level in levels)
            if not has_previous_day or not has_previous_week:
                day_report["status"] = "missing_history"
                day_report["reason"] = "Previous trading day or previous Monday-Friday week has no candles"
            else:
                trade = None
                recent_candles = []
                latest_gap = None
                for candle in candles.itertuples(index=False):
                    recent_candles.append(candle)
                    if len(recent_candles) > 3:
                        recent_candles.pop(0)
                    gap = _fair_value_gap(recent_candles)
                    if gap is not None:
                        latest_gap = gap
                    if trade is None:
                        signal = _entry_signal(candle, levels)
                        if signal is None:
                            continue
                        direction, swept = signal
                        entry = float(candle.close)
                        stop = float(candle.low) - stop_buffer if direction == "long" else float(candle.high) + stop_buffer
                        risk = abs(entry - stop)
                        if risk <= 0:
                            raise ValueError(f"Invalid zero-risk entry at {candle.datetime}")
                        target = entry + risk * reward_risk if direction == "long" else entry - risk * reward_risk
                        overlapping = [
                            level for level in levels
                            if any(
                                level.side == swept_level.side
                                and abs(level.price - swept_level.price) <= overlap_tolerance
                                for swept_level in swept
                            )
                        ]
                        trade = {
                            "entry_time": candle.datetime,
                            "entry": entry,
                            "direction": direction,
                            "stop": stop,
                            "target": target,
                            "swept_levels": swept,
                            "overlapping_levels": overlapping,
                            "fair_value_gap": latest_gap,
                        }
                        continue

                    hit_target = candle.high >= trade["target"] if trade["direction"] == "long" else candle.low <= trade["target"]
                    hit_stop = candle.low <= trade["stop"] if trade["direction"] == "long" else candle.high >= trade["stop"]
                    if hit_stop:
                        reason = "stop_and_target_same_candle_stop_first" if hit_target else "stop"
                        _close_trade(trade, candle, trade["stop"], reason)
                        break
                    if hit_target:
                        _close_trade(trade, candle, trade["target"], "target")
                        break

                if trade is not None:
                    if "exit" not in trade:
                        final_candle = next(candles.iloc[[-1]].itertuples(index=False))
                        _close_trade(trade, final_candle, float(final_candle.close), "day_end_close")
                    day_report["status"] = trade["result"]
                    day_report["trade"] = trade
                    report["closed_trades"].append(trade)
            report["days"].append(day_report)

        day_high, day_low = float(candles["high"].max()), float(candles["low"].min())
        daily_history.append((day, day_high, day_low))
        daily_history = [item for item in daily_history if item[0] >= day - timedelta(days=14)]
        week = _week_start(day)
        if week in weekly_history:
            old_high, old_low = weekly_history[week]
            day_high, day_low = max(day_high, old_high), min(day_low, old_low)
        weekly_history[week] = (day_high, day_low)
        weekly_history = {key: value for key, value in weekly_history.items() if key >= week - timedelta(days=7)}

    return report
