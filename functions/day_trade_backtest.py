"""Run the M5 liquidity-sweep strategy against MT5 history."""

import argparse
from datetime import date, datetime, time, timedelta, timezone

import MetaTrader5 as mt5

from day_trade_logic import backtest_days
from fetch_mt5 import connect_to_mt5, load_mt5_data
from performance import calculate_performance


def parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Backtest UTC M5 liquidity sweeps")
    parser.add_argument("--symbol", default="GOLD")
    parser.add_argument("--timeframe", default="m5", choices=["m5"])
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2025, 1, 6))
    parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--stop-buffer", type=float, default=0.5, help="Price units beyond the sweep wick")
    parser.add_argument("--overlap-tolerance", type=float, default=3.0, help="Price units for level overlap")
    parser.add_argument("--no-plots", action="store_true", help="Accepted for compatibility; day-trade plots are not available")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None):
    args = parse_args(argv)
    if args.end_date < args.start_date:
        raise ValueError("--end-date must be on or after --start-date")
    connect_to_mt5()
    try:
        df = load_mt5_data(args.symbol, "m5", args.start_date - timedelta(days=21), args.end_date)
    finally:
        mt5.shutdown()

    cutoff = min(
        datetime.combine(args.end_date + timedelta(days=1), time.min, tzinfo=timezone.utc),
        datetime.now(timezone.utc),
    ).replace(tzinfo=None)
    df = df[df["datetime"] + timedelta(minutes=5) <= cutoff].reset_index(drop=True)
    if not df["datetime"].dt.date.between(args.start_date, args.end_date).any():
        raise ValueError("No completed M5 candles are available in the requested date range")
    report = backtest_days(df, args.start_date, args.end_date, args.stop_buffer, overlap_tolerance=args.overlap_tolerance)
    performance = calculate_performance(report["closed_trades"])
    for day in report["days"]:
        if day["status"] == "missing_history":
            print(f"{day['date']}: skipped: {day['reason']}")
        elif "trade" in day:
            trade = day["trade"]
            levels = ", ".join(f"{level.source} {level.side} {level.price:.2f}" for level in trade["swept_levels"])
            gap = trade["fair_value_gap"]
            gap_text = f"{gap.direction} [{gap.lower:.2f}, {gap.upper:.2f}]" if gap else "none"
            print(
                f"{trade['entry_time']} UTC bar: {trade['direction']} {trade['entry']:.2f}, "
                f"stop {trade['stop']:.2f}, target {trade['target']:.2f}, "
                f"exit {trade['exit']:.2f} ({trade['exit_reason']}); "
                f"swept: {levels}; overlapping levels: {len(trade['overlapping_levels'])}; latest FVG: {gap_text}"
            )
    print(f"Days checked: {len(report['days'])}")
    print(f"Days missing previous history: {sum(day['status'] == 'missing_history' for day in report['days'])}")
    print(f"Closed trades: {performance['closed_trades']}")
    print(f"Wins: {sum(trade['result'] == 'win' for trade in report['closed_trades'])}")
    print(f"Losses: {sum(trade['result'] == 'loss' for trade in report['closed_trades'])}")
    print(f"Breakevens: {sum(trade['result'] == 'breakeven' for trade in report['closed_trades'])}")
    print(f"Day-end closes: {sum(trade['exit_reason'] == 'day_end_close' for trade in report['closed_trades'])}")
    print(f"Win rate: {performance['win_rate']:.2f}%")
    print(f"Net profit: {performance['net_profit']:+.2f} price units")
    print(f"Average R: {performance['average_r']:+.2f}R")
    print(f"Maximum closed-trade drawdown: {performance['max_drawdown']:.2f} price units")


if __name__ == "__main__":
    main()
