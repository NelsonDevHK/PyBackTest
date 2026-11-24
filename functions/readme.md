# PyBackTest: Current Program Guide

## What the program does today

PyBackTest is a research backtester for a weekly price-action channel idea on gold or another MT5 symbol. It gets historical candles from MetaTrader 5 (MT5), checks each week for a channel setup, simulates at most one trade for that week, and prints trade-performance statistics.

The backtest does **not** place live orders. It is for testing the current rules against historical prices. The default instrument is `GOLD`, the default candle interval is M5, the start date is 2025-01-06, and the end date defaults to today.

The command prints the date range of each week as it starts processing it. The summary and optional PDFs are produced after all weeks have been processed.

## Graph choice

Trade graphs are optional. **No graph files are created by default.** Choose either:

- `--plot-trades`: create separate PDFs for wins, losses, breakevens, and week-end exits.
- `--no-plots`: explicitly run without trade graphs.

The PDFs use H1 candles for easier viewing, even when the backtest uses M5 candles. Each trade chart shows the channel setup through formation and the trade through exit. The exit candle is highlighted, and each chart marks entry, exit, channel, target, stop, and price-unit profit or loss. The winning PDF is based on realized P/L, so a profitable week-end close remains a win there and also appears in the separate week-end PDF. The target-hit count is reported separately so target exits can be distinguished from profitable time exits.

## Getting ready

Run the commands below from the `functions` directory. The project needs its Python dependencies and an MT5 terminal/account configured for the project. MT5 credentials are loaded from the project-root `.env` file; keep that file private and do not commit credentials.

If the project virtual environment is set up at the project root, use its interpreter like this in PowerShell:

```powershell
..\.venv\Scripts\python.exe historical_test.py --help
```

You can use `python` instead if it points to an environment with the packages listed in `requirements.txt` and the MT5 package installed.

## Commands

### Run the backtest without graphs

This is the default behavior. The final flag is optional, but makes the choice explicit:

```powershell
python historical_test.py --symbol GOLD --timeframe m5 --start-date 2025-01-06 --end-date 2026-11-05 --no-plots
```

For default symbol, interval, and dates, simply run:

```powershell
python historical_test.py
```

### Run the backtest and create separate win/loss graphs

```powershell
python historical_test.py --symbol GOLD --timeframe m5 --start-date 2025-01-06 --end-date 2026-11-05 --plot-trades
```

By default, this writes separate files:

- `reports/winning_trades.pdf`
- `reports/losing_trades.pdf`
- `reports/breakeven_trades.pdf` (only when a trade closes at exactly its entry price)
- `reports/week_end_trades.pdf` (all trades closed at the weekly cutoff; this is separate from target-hit winners)

To choose different paths:

```powershell
python historical_test.py --plot-trades --wins-output reports/wins.pdf --losses-output reports/losses.pdf --breakeven-output reports/breakeven.pdf --week-end-output reports/week_end.pdf
```

`--plot-wins` is kept as a compatibility alias for `--plot-trades`; it creates the same outcome and week-end PDFs. The older `--plot-output reports/results.pdf` option is also accepted and produces separate suffixed PDFs, including `reports/results_week_end.pdf`.

### Inspect one historical candle chart

`price_action_historical.py` is a separate chart-inspection tool. It always opens one price chart; the `--no-plots` option above applies to the batch backtest, not this inspection script.

```powershell
python price_action_historical.py --symbol GOLD --timeframe h1 --start-date 2026-08-03 --end-date 2026-08-07
```

### Download daily candle CSV files

`fetch_mt5.py` is an optional downloader. It saves one CSV per day under the project `5MinutesData` directory:

```powershell
python fetch_mt5.py --symbol GOLD --timeframe m5 --start-date 2026-08-03 --end-date 2026-08-07
```

The weekly backtest currently requests its candles directly from MT5. It does not read those saved CSV files.

### Run the channel causality tests

From the `functions` directory, using the project virtual environment:

```powershell
..\.venv\Scripts\python.exe -m unittest discover -s ..\tests -p "test_channel_causality.py" -v
```

The tests check that later prices do not change horizontal or sloping channel entries, the entry candle cannot trigger an earlier exit, invalid targets are skipped, and incomplete cutoff candles are excluded. They use synthetic data and do not connect to MT5.

### Timeframes

The weekly backtest accepts MT5 intervals `m1`, `m5`, `m15`, `m30`, `h1`, `h4`, and `d1`. Weekly and monthly candles are excluded because they can span the weekly cutoff. Only candles closed by the end of the requested window and the current time are used. Use the exact symbol name shown by your MT5 broker; `GOLD` is only the default.

## What each source file does

| File | Responsibility |
| --- | --- |
| `historical_test.py` | Main weekly backtest. Splits the date range into Monday–Friday windows, gets candles from MT5, calls the channel detector and trade simulator, counts outcomes, calculates statistics, and optionally writes the win/loss PDFs. |
| `price_action_logic.py` | Detects a possible sloping channel or horizontal support/resistance channel from the candle data. `get_channel()` is the main entry point. |
| `price_action_historical.py` | Loads candles directly from MT5, simulates one trade from a confirmed channel with `simulate_trade()`, and offers the separate one-chart inspection command with `plot_candles()`. |
| `fetch_mt5.py` | Defines supported MT5 timeframes, connects to MT5, normalizes symbol names, and optionally downloads daily CSV files. |
| `path_utils.py` | Locates the project folder, loads the project-root `.env` file, and identifies the `5MinutesData` folder. |
| `requirements.txt` | Lists the Python packages used by the project. |

`OneHour_df()` in `price_action_logic.py` is an auxiliary resampling helper. The active weekly backtest calls the channel detector on successive candle prefixes in the selected timeframe; the trade PDFs are separately aggregated to H1 for display. The separate chart-inspection tool shows a retrospective channel for its complete requested range, not a historical entry.

## Strategy logic walkthrough

This is the current experimental rule set, described in trading terms rather than implementation details:

1. **Review one trading week at a time.** The backtest requests each Monday-to-Friday period in the chosen date range. Weeks with no usable MT5 candles or no confirmed channel are counted as skipped.
2. **Look for a channel one candle at a time.** On each closed candle, the detector examines only candles available so far that week. It prefers a sloping channel when one qualifies; otherwise it tries a horizontal range. The first valid channel may form on any weekday.
3. **Choose a direction.** The historical touch completing two accepted touches on each boundary determines the direction: resistance leads to a short and support leads to a long. This touch can precede the candle where the channel is first knowable because pivots and reactions need later confirmation.
4. **Enter when the channel forms.** The trade enters at the close of the first candle where the complete channel is detectable. No later candle changes the selected channel. Timestamps identify candle opens, although entry uses the candle close.
5. **Set a target across the channel and a stop behind the entry.** A long targets the upper channel boundary and a short targets the lower boundary at entry. The stop distance is based on the entry-to-target distance using the current fixed 2.5 reward/risk setting. If the target is not beyond the entry in the trade direction, the week is skipped.
6. **Walk forward through the rest of the week.** After entry, the trade remains active until target or stop is reached, or until the last available weekly candle. A target hit is counted as a target hit; a stop hit is a loss. The overall win/loss label follows realized P/L. If one candle reaches both, it conservatively assumes the stop was hit first. If neither is hit by the end of the weekly window, the trade is closed at the last available candle's close (normally Friday's close). Its realized P/L is included in the summary and result-based graph, and it also appears in the separate week-end PDF.
7. **Summarize closed results.** The command prints weekly counts plus win rate, gross and net results, profit factor, expectancy, average win/loss, average R, and maximum drawdown. It also prints target-hit count and week-end-close count. If graphs were requested, it creates separate charts for target hits, losses, breakevens, and week-end exits.

## Understanding the report

- **Weeks checked:** weekly date windows considered.
- **Channel catches:** weeks where a confirmed channel was found and a trade simulation was started.
- **Week skips:** weeks with missing data or without a confirmed channel.
- **Wins / losses:** the summary still reports realized profit signs, including positive or negative time exits. The winning PDF is stricter and contains only actual target hits; inspect the week-end PDF for trades closed by time instead.
- **Breakeven trades:** trades closed at exactly their entry price, with zero price-unit profit or loss.
- **Open at week end:** should normally be zero because unresolved trades are closed at the last available candle close. It remains in the report as a guard for cases where a trade cannot be completed.
- **Closed trades / win rate:** includes wins, losses, and breakevens; breakevens count as closed trades but not as wins for the win-rate numerator.
- **Gross profit / gross loss / net profit:** totals from closed trade price movements, not cash/account-currency values.
- **Profit factor:** gross profit divided by the absolute value of gross loss.
- **Expectancy:** average realized result per closed trade.
- **Average R:** average closed-trade result measured against the simulated stop distance.
- **Maximum drawdown:** largest peak-to-trough decline in the cumulative sequence of closed trade results.

All P/L and drawdown figures are in **price units**. Position sizing, contract value, spread, commissions, and slippage are not modeled, so these numbers are not account-currency returns and should not be treated as live-trading results.

## Current limitations

- This is a historical research tool, not a live execution system.
- There is at most one simulated trade per weekly window.
- Detection reevaluates the history at each candle, so long date ranges and small timeframes can be slow.
- Unresolved trades are forcibly closed at the last candle in the weekly data window; this is a backtest cutoff rule, not evidence that a live broker would close at that price.
- The reward/risk setting is fixed at 2.5 in the current simulator.
- A same-candle stop/target ambiguity is resolved as a loss.
- Trading costs and account-level position sizing are not included.
- Historical MT5 candles and channel detection can vary by broker, symbol, timeframe, and available history.
- The strategy needs further testing on separate, out-of-sample periods before its results can be considered reliable.