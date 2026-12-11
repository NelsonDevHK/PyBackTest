# PyBackTest: M5 liquidity-sweep day trading

This historical backtester uses UTC M5 candles from MetaTrader 5. It does not place live orders. The default symbol is `GOLD`, the default start date is 2025-01-06, and the default end date is today. It fetches 21 calendar days of warm-up candles before the requested start.

## Setup and run

Configure MT5 and the project-root `.env` file, and install the dependencies in `requirements.txt`. Keep credentials private. From the `functions` directory:

```powershell
..\.venv\Scripts\python.exe historical_test.py --symbol GOLD --start-date 2026-08-03 --end-date 2026-08-21 --stop-buffer 0.5 --overlap-tolerance 3
```

Use `historical_test.py --help` for all options. Only M5 is supported. The command prints each trade and summary statistics; chart PDFs are not supported. The optional `fetch_mt5.py` command downloads daily CSVs, but the backtest requests candles directly from MT5.

## Strategy

- Each day uses the previous observed trading day's high/low, the previous Monday-Friday week's high/low, and each completed weekday's high/low from the preceding 14 calendar days. These are daily extremes, not two-sided pivot patterns. A day is skipped if the previous observed trading day or previous-week data is unavailable. Missing candles can make levels incomplete.
- A long triggers when an M5 candle's low is strictly below a stored low and its close is strictly above that level. A short triggers when its high is strictly above a stored high and its close is strictly below it. A candle sweeping both sides is ignored.
- Entry is at the sweep candle's close, with at most one trade per UTC day. The printed entry timestamp is the start of the M5 candle. All swept levels and the number of same-side levels within 3.0 price units of a swept level are shown. Overlap is informational and does not filter entries.
- The stop is beyond the sweep candle's wick by 0.5 price units by default; the fixed target is twice the entry-to-stop distance. Neither is proven optimal. Compare alternatives out of sample and account for trading costs. Use `--stop-buffer` and `--overlap-tolerance` to change those price-unit values.
- A bullish three-candle fair value gap exists when the third candle's low exceeds the first candle's high; a bearish gap exists when its high is below the first candle's low. Only consecutive M5 bars from the current day are used. The latest gap found by entry is reported as context, even if subsequently filled or opposite to the trade; it does not trigger or filter entries.
- Stop and target checks start on the candle after entry. If both are touched in one candle, stop wins. An unresolved trade closes at the last available candle's close that day; an incomplete current day or missing data therefore produces a provisional time exit.
- Spread, commissions, slippage, sizing and account-currency P/L are not modeled.

## Tests

From the `functions` directory:

```powershell
..\.venv\Scripts\python.exe -m unittest discover -s ..\tests -v
```

The former channel strategy and its materials are archived under `old_work` at the project root.
