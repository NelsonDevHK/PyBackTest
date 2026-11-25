"""Run the channel strategy over one MT5 data window per week."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import MetaTrader5 as mt5
import pandas as pd
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

from fetch_mt5 import connect_to_mt5
from price_action_historical import load_mt5_data, simulate_trade
from price_action_logic import find_first_channel


BAR_DURATIONS = {
	"m1": timedelta(minutes=1),
	"m5": timedelta(minutes=5),
	"m15": timedelta(minutes=15),
	"m30": timedelta(minutes=30),
	"h1": timedelta(hours=1),
	"h4": timedelta(hours=4),
	"d1": timedelta(days=1),
}


def monday_weeks(start_date: date, end_date: date):
	current = start_date - timedelta(days=start_date.weekday())
	while current <= end_date:
		week_end = current + timedelta(days=4)
		if week_end >= start_date and current <= end_date:
			yield max(current, start_date), min(week_end, end_date)
		current += timedelta(days=7)


def run_backtest(
	symbol: str,
	timeframe: str,
	start_date: date,
	end_date: date,
	collect_winner_charts: bool = False,
) -> dict:
	timeframe_key = timeframe.lower()
	if timeframe_key not in BAR_DURATIONS:
		raise ValueError("Weekly backtests require a timeframe from m1 through d1.")

	report = {
		"weeks_checked": 0,
		"channel_catches": 0,
		"week_skips": 0,
		"wins": 0,
		"target_hits": 0,
		"losses": 0,
		"breakeven_trades": 0,
		"open_trades": 0,
		"week_end_closes": 0,
		"weeks": [],
		"closed_trades": [],
	}
	if collect_winner_charts:
		report["trade_charts"] = []
		report["week_end_trade_charts"] = []

	for week_start, week_end in monday_weeks(start_date, end_date):
		report["weeks_checked"] += 1
		print(f"Processing week {report['weeks_checked']}: {week_start} to {week_end}", flush=True)
		week = {"start": week_start, "end": week_end}
		try:
			df = load_mt5_data(symbol, timeframe, week_start, week_end)
		except RuntimeError as exc:
			report["week_skips"] += 1
			week["status"] = "skip"
			week["reason"] = str(exc)
			report["weeks"].append(week)
			continue

		cutoff = min(
			datetime.combine(week_end + timedelta(days=1), time.min, tzinfo=timezone.utc),
			datetime.now(timezone.utc),
		).replace(tzinfo=None)
		df = df[df["datetime"] + BAR_DURATIONS[timeframe_key] <= cutoff].reset_index(drop=True)
		channel = find_first_channel(df)
		has_channel = channel.get("structure") != "no_channel" and channel.get("confirmation_time") is not None
		trade = simulate_trade(df, channel) if has_channel else None
		if not has_channel:
			report["week_skips"] += 1
			week["status"] = "skip"
			week["reason"] = "no confirmed channel"
		else:
			report["channel_catches"] += 1
			if trade is None:
				report["week_skips"] += 1
				week["status"] = "skip"
				week["reason"] = "confirmed channel could not be simulated (including invalid target position)"
				report["weeks"].append(week)
				continue

			week["status"] = trade["result"]
			week["trade"] = trade
			if trade["exit_reason"] == "target":
				report["target_hits"] += 1
			if trade["result"] in {"win", "loss", "breakeven"}:
				report["closed_trades"].append(trade)
			if trade["exit_reason"] == "week_end_close":
				report["week_end_closes"] += 1
			if collect_winner_charts and trade["result"] in {"win", "loss", "breakeven"}:
				chart_df = df
				if BAR_DURATIONS[timeframe_key] > timedelta(hours=1):
					chart_df = load_mt5_data(symbol, "h1", week_start, week_end)
				trade_chart = {
						"start": week_start,
						"end": week_end,
						"df": chart_df,
						"channel": channel,
						"trade": trade,
					}
				report["trade_charts"].append(trade_chart)
				if trade["exit_reason"] == "week_end_close":
					report["week_end_trade_charts"].append(trade_chart)
			result_key = {
				"win": "wins",
				"loss": "losses",
				"breakeven": "breakeven_trades",
				"open": "open_trades",
			}.get(trade["result"])
			if result_key == "open_trades":
				report["open_trades"] += 1
			elif result_key is not None:
				report[result_key] += 1
		report["weeks"].append(week)

	report["performance"] = calculate_performance(report["closed_trades"])
	return report


def calculate_performance(closed_trades: list[dict]) -> dict:
	"""Summarize realized closed-trade results in price units and R multiples."""
	profits = [float(trade["profit"]) for trade in closed_trades]
	wins = [profit for profit in profits if profit > 0]
	losses = [profit for profit in profits if profit < 0]
	gross_profit = sum(wins)
	gross_loss = abs(sum(losses))
	equity = 0.0
	peak = 0.0
	max_drawdown = 0.0
	for profit in profits:
		equity += profit
		peak = max(peak, equity)
		max_drawdown = max(max_drawdown, peak - equity)

	return {
		"closed_trades": len(profits),
		"win_rate": len(wins) / len(profits) * 100 if profits else 0.0,
		"gross_profit": gross_profit,
		"gross_loss": gross_loss,
		"net_profit": sum(profits),
		"profit_factor": gross_profit / gross_loss if gross_loss else None,
		"expectancy": sum(profits) / len(profits) if profits else 0.0,
		"average_win": sum(wins) / len(wins) if wins else 0.0,
		"average_loss": sum(losses) / len(losses) if losses else 0.0,
		"average_r": (
			sum(float(trade["r_multiple"]) for trade in closed_trades) / len(profits)
			if profits
			else 0.0
		),
		"max_drawdown": max_drawdown,
	}


def _hourly_chart_data(df: pd.DataFrame, channel: dict) -> pd.DataFrame:
	"""Aggregate plotted candles to H1 and align channel values to each H1 bar."""
	hourly = (
		df.set_index("datetime")
		.resample("1h", label="left", closed="left")
		.agg({"open": "first", "high": "max", "low": "min", "close": "last"})
		.dropna()
		.reset_index()
	)
	channel_frame = pd.DataFrame(
		{
			"datetime": pd.to_datetime(channel["x"]).dt.floor("h"),
			"upper": channel["upper"],
			"lower": channel["lower"],
		}
	)
	hourly_channel = channel_frame.groupby("datetime", as_index=False).first()
	hourly = hourly.merge(hourly_channel, on="datetime", how="left")
	hourly[["upper", "lower"]] = hourly[["upper", "lower"]].ffill()
	return hourly


def _hourly_bar_index(hourly: pd.DataFrame, event_time) -> int:
	bar_start = pd.Timestamp(event_time).floor("h")
	matches = hourly.index[hourly["datetime"] == bar_start]
	if matches.empty:
		raise ValueError(f"No H1 candle contains event time {event_time}")
	return int(matches[0])


def _plot_trade(ax, trade_chart: dict, symbol: str, timeframe: str, trade_number: int):
	df = trade_chart["df"]
	channel = trade_chart["channel"]
	trade = trade_chart["trade"]
	result = trade["result"]
	hourly = _hourly_chart_data(df, channel)
	bar_duration = pd.Timedelta(BAR_DURATIONS[timeframe.lower()])
	entry_time = pd.Timestamp(trade["entry_time"]) + bar_duration - pd.Timedelta(nanoseconds=1)
	exit_time = pd.Timestamp(trade["exit_time"])
	if trade["exit_reason"] == "week_end_close":
		exit_time += bar_duration - pd.Timedelta(nanoseconds=1)
	entry_index = _hourly_bar_index(hourly, entry_time)
	exit_index = _hourly_bar_index(hourly, exit_time)
	window = hourly
	x_positions = mdates.date2num(window["datetime"])
	bar_width = 1 / 24 * 0.65
	entry_x = mdates.date2num(hourly.loc[entry_index, "datetime"])
	exit_x = mdates.date2num(hourly.loc[exit_index, "datetime"])
	exit_candle = hourly.loc[exit_index]
	exit_price = float(trade["exit"])
	if bar_duration <= pd.Timedelta(hours=1) and not float(exit_candle["low"]) <= exit_price <= float(exit_candle["high"]):
		raise ValueError(
			f"{result.title()} trade {trade_number} exit price {exit_price:.5f} is outside its H1 candle "
			f"range [{exit_candle['low']:.5f}, {exit_candle['high']:.5f}]"
		)
	if trade["exit_reason"] == "target" and bar_duration <= pd.Timedelta(hours=1):
		target = float(trade["target"])
		target_hit_in_h1 = (
			float(exit_candle["high"]) >= target
			if trade["direction"] == "long"
			else float(exit_candle["low"]) <= target
		)
		if not target_hit_in_h1:
			raise ValueError(f"Target-win trade {trade_number} did not reach its target in the displayed H1 candle")

	exit_span_start = mdates.date2num(pd.Timestamp(trade["exit_time"]))
	exit_span_end = exit_span_start + bar_duration / pd.Timedelta(days=1)
	ax.axvspan(
		exit_span_start if bar_duration > pd.Timedelta(hours=1) else exit_x - bar_width / 2,
		exit_span_end if bar_duration > pd.Timedelta(hours=1) else exit_x + bar_width / 2,
		color="#ff9f1c",
		alpha=0.18,
		label=f"Exit candle ({timeframe.upper()})" if bar_duration > pd.Timedelta(hours=1) else "Exit candle (H1)",
		zorder=0,
	)
	week_monday = pd.Timestamp(trade_chart["start"])
	week_monday -= pd.Timedelta(days=week_monday.day_of_week)
	setup_start = mdates.date2num(week_monday)
	setup_end = mdates.date2num(pd.Timestamp(trade["entry_time"]) + bar_duration)
	ax.axvspan(
		setup_start,
		setup_end,
		color="#78879a",
		alpha=0.08,
		label="Channel setup (to formation)",
		zorder=0,
	)
	for x, open_price, high, low, close in zip(
		x_positions, window["open"], window["high"], window["low"], window["close"]
	):
		color = "#16834a" if close >= open_price else "#cf3d4f"
		ax.vlines(x, low, high, color=color, linewidth=0.8, zorder=2)
		ax.add_patch(
			Rectangle(
				(x - bar_width / 2, min(open_price, close)),
				bar_width,
				max(abs(close - open_price), 1e-8),
				facecolor=color,
				edgecolor=color,
				linewidth=0.6,
				zorder=3,
			)
		)

	channel_dates = mdates.date2num(window["datetime"])
	upper = window["upper"].to_numpy()
	lower = window["lower"].to_numpy()
	ax.fill_between(channel_dates, lower, upper, color="#4285f4", alpha=0.10, label="Channel range", zorder=1)
	ax.plot(channel_dates, upper, color="#2864c5", linewidth=1.3, label="Channel boundaries", zorder=4)
	ax.plot(channel_dates, lower, color="#2864c5", linewidth=1.3, zorder=4)

	entry_price = float(trade["entry"])
	profit = float(trade["profit"])
	actual_exit_time = pd.Timestamp(trade["exit_time"]).strftime("%Y-%m-%d %H:%M UTC")
	exit_time_label = (
		f"{timeframe.upper()} bar starting {actual_exit_time}"
		if bar_duration > pd.Timedelta(hours=1)
		else actual_exit_time
	)
	result_color = {"win": "#16834a", "loss": "#cf3d4f", "breakeven": "#8a6d3b"}[result]

	if bar_duration <= pd.Timedelta(hours=1):
		ax.add_patch(
			Rectangle(
				(exit_x - bar_width / 2, float(exit_candle["low"])),
				bar_width,
				max(float(exit_candle["high"] - exit_candle["low"]), 1e-8),
				fill=False,
				edgecolor="#ef7d00",
				linewidth=2,
				zorder=5,
			)
		)
	ax.axhline(float(trade["target"]), color="#16834a", linestyle="--", linewidth=0.9, alpha=0.8, label="Target")
	ax.axhline(float(trade["stop"]), color="#cf3d4f", linestyle=":", linewidth=0.9, alpha=0.8, label="Stop")
	ax.scatter(entry_x, entry_price, marker="^", color="#00a65a", edgecolor="white", s=85, zorder=6, label="Entry")
	ax.scatter(exit_x, exit_price, marker="X", color="#e05a33", edgecolor="white", s=75, zorder=7, label="Exit price")
	ax.annotate(
		f"Entry {entry_price:.2f}",
		(entry_x, entry_price),
		xytext=(7, 12),
		textcoords="offset points",
		color="#08733f",
		fontsize=8,
	)
	ax.annotate(
		f"Exit {exit_price:.2f}\n{exit_time_label}",
		(exit_x, exit_price),
		xytext=(10, -32),
		textcoords="offset points",
		arrowprops={"arrowstyle": "->", "color": "#b43c23"},
		color="#b43c23",
		fontsize=8,
	)
	ax.text(
		0.02,
		0.97,
		f"Profit: {profit:+.2f} price units",
		transform=ax.transAxes,
		va="top",
		fontsize=9,
		fontweight="bold",
		bbox={"boxstyle": "round,pad=0.3", "facecolor": "white", "edgecolor": result_color},
	)

	week_label = f"{trade_chart['start']} to {trade_chart['end']}"
	ax.set_title(
		f"{symbol.upper()} H1 candles | Backtest {timeframe.upper()} | #{trade_number} | "
		f"{week_label} | {trade['direction'].upper()} {result.upper()}",
		fontsize=10,
	)
	ax.xaxis.set_major_locator(mdates.HourLocator(interval=12))
	ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
	ax.tick_params(axis="x", labelrotation=25, labelsize=7)
	ax.tick_params(axis="y", labelsize=8)
	ax.grid(True, color="#b8c0cc", alpha=0.35, linewidth=0.5)
	ax.legend(loc="best", fontsize=7, framealpha=0.9, ncol=2)
	ax.set_ylabel("Price")
	ax.set_xlim(
		mdates.date2num(week_monday) - bar_width / 2,
		mdates.date2num(week_monday + pd.Timedelta(days=5)),
	)


def _save_trade_pdf(
	trade_charts: list[dict],
	symbol: str,
	timeframe: str,
	output_path: str,
	result_label: str,
) -> int:
	if not trade_charts:
		print(f"No {result_label.lower()} trades to plot.")
		return 0

	output_file = Path(output_path)
	output_file.parent.mkdir(parents=True, exist_ok=True)
	trades_per_page = 4
	with PdfPages(output_file) as pdf:
		for page_start in range(0, len(trade_charts), trades_per_page):
			fig, axes = plt.subplots(2, 2, figsize=(16, 11), squeeze=False)
			for offset, ax in enumerate(axes.flat):
				trade_index = page_start + offset
				if trade_index >= len(trade_charts):
					ax.set_visible(False)
					continue
				_plot_trade(ax, trade_charts[trade_index], symbol, timeframe, trade_index + 1)
			fig.suptitle(
				f"{symbol.upper()} H1 charts (backtest {timeframe.upper()}) — {result_label} channel trades "
				f"({page_start + 1}–{min(page_start + trades_per_page, len(trade_charts))} of {len(trade_charts)})",
				fontsize=15,
				fontweight="bold",
			)
			fig.tight_layout(rect=(0, 0, 1, 0.96))
			pdf.savefig(fig)
			plt.close(fig)

	print(f"Saved {len(trade_charts)} {result_label.lower()} trade charts to {output_file.resolve()}")
	return len(trade_charts)


def plot_trade_outcomes(
	report: dict,
	symbol: str,
	timeframe: str,
	wins_output_path: str = "reports/winning_trades.pdf",
	losses_output_path: str = "reports/losing_trades.pdf",
	breakeven_output_path: str = "reports/breakeven_trades.pdf",
	week_end_output_path: str = "reports/week_end_trades.pdf",
) -> dict[str, int]:
	"""Save target wins, losses, breakevens, and week-end-close H1 chart PDFs."""
	trade_charts = report.get("trade_charts", [])
	charts_by_result = {
		"wins": [item for item in trade_charts if item["trade"]["result"] == "win"],
		"losses": [item for item in trade_charts if item["trade"]["result"] == "loss"],
		"breakeven": [item for item in trade_charts if item["trade"]["result"] == "breakeven"],
	}
	return {
		"wins": _save_trade_pdf(charts_by_result["wins"], symbol, timeframe, wins_output_path, "Winning"),
		"losses": _save_trade_pdf(charts_by_result["losses"], symbol, timeframe, losses_output_path, "Losing"),
		"breakeven": _save_trade_pdf(
			charts_by_result["breakeven"], symbol, timeframe, breakeven_output_path, "Breakeven"
		),
		"week_end": _save_trade_pdf(
			report.get("week_end_trade_charts", []),
			symbol,
			timeframe,
			week_end_output_path,
			"Week-end close",
		),
	}


def parse_args():
	parser = argparse.ArgumentParser(description="Backtest the channel strategy week by week")
	parser.add_argument("--symbol", default="GOLD")
	parser.add_argument("--timeframe", default="m5", choices=sorted(BAR_DURATIONS))
	parser.add_argument("--start-date", type=date.fromisoformat, default=date(2025, 1, 6))
	parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
	plot_group = parser.add_mutually_exclusive_group()
	plot_group.add_argument(
		"--plot-trades",
		"--plot-wins",
		dest="plot_trades",
		action="store_true",
		help="Save a chart for every closed win and loss to a PDF (--plot-wins is a legacy alias)",
	)
	plot_group.add_argument(
		"--no-plots",
		dest="plot_trades",
		action="store_false",
		help="Do not create trade chart PDFs (the default)",
	)
	parser.set_defaults(plot_trades=False)
	parser.add_argument(
		"--wins-output",
		default="reports/winning_trades.pdf",
		help="PDF output path for winning-trade charts",
	)
	parser.add_argument(
		"--losses-output",
		default="reports/losing_trades.pdf",
		help="PDF output path for losing-trade charts",
	)
	parser.add_argument(
		"--breakeven-output",
		default="reports/breakeven_trades.pdf",
		help="PDF output path for breakeven-trade charts",
	)
	parser.add_argument(
		"--week-end-output",
		default="reports/week_end_trades.pdf",
		help="PDF output path for trades closed at the weekly cutoff",
	)
	parser.add_argument(
		"--plot-output",
		default=None,
		help="Legacy base filename; writes separate <name>_wins.pdf and <name>_losses.pdf files",
	)
	return parser.parse_args()


def main():
	args = parse_args()
	if args.end_date < args.start_date:
		raise ValueError("--end-date must be on or after --start-date")

	connect_to_mt5()
	try:
		report = run_backtest(
			args.symbol,
			args.timeframe,
			args.start_date,
			args.end_date,
			collect_winner_charts=args.plot_trades,
		)
	finally:
		mt5.shutdown()

	print(f"Weeks checked: {report['weeks_checked']}")
	print(f"Channel catches: {report['channel_catches']}")
	print(f"Week skips: {report['week_skips']}")
	print(f"Wins: {report['wins']}")
	print(f"Target hits: {report['target_hits']}")
	print(f"Losses: {report['losses']}")
	print(f"Breakeven trades: {report['breakeven_trades']}")
	print(f"Open at week end: {report['open_trades']}")
	print(f"Closed at week end: {report['week_end_closes']}")
	performance = report["performance"]
	profit_factor = performance["profit_factor"]
	profit_factor_text = f"{profit_factor:.2f}" if profit_factor is not None else "n/a (no losses)"
	print(f"Closed trades: {performance['closed_trades']}")
	print(f"Win rate (closed trades): {performance['win_rate']:.2f}%")
	print(f"Gross profit: {performance['gross_profit']:+.2f} price units")
	print(f"Gross loss: {-performance['gross_loss']:+.2f} price units")
	print(f"Net profit: {performance['net_profit']:+.2f} price units")
	print(f"Profit factor: {profit_factor_text}")
	print(f"Expectancy per closed trade: {performance['expectancy']:+.2f} price units")
	print(f"Average win: {performance['average_win']:+.2f} price units")
	print(f"Average loss: {performance['average_loss']:+.2f} price units")
	print(f"Average R per closed trade: {performance['average_r']:+.2f}R")
	print(f"Maximum closed-trade drawdown: {performance['max_drawdown']:.2f} price units")
	if args.plot_trades:
		wins_output = args.wins_output
		losses_output = args.losses_output
		if args.plot_output:
			base_path = Path(args.plot_output)
			suffix = base_path.suffix or ".pdf"
			stem = base_path.stem if base_path.suffix else base_path.name
			if wins_output == "reports/winning_trades.pdf":
				wins_output = str(base_path.with_name(f"{stem}_wins{suffix}"))
			if losses_output == "reports/losing_trades.pdf":
				losses_output = str(base_path.with_name(f"{stem}_losses{suffix}"))
			breakeven_output = str(base_path.with_name(f"{stem}_breakeven{suffix}"))
			week_end_output = str(base_path.with_name(f"{stem}_week_end{suffix}"))
		else:
			breakeven_output = args.breakeven_output
			week_end_output = args.week_end_output
		plotted = plot_trade_outcomes(
			report,
			args.symbol,
			args.timeframe,
			wins_output,
			losses_output,
			breakeven_output,
			week_end_output,
		)
		if plotted["wins"] != report["wins"]:
			print(f"Warning: plotted {plotted['wins']} wins, but the backtest reports {report['wins']}.")
		if plotted["losses"] != report["losses"]:
			print(f"Warning: plotted {plotted['losses']} losses, but the backtest reports {report['losses']}.")
		if plotted["breakeven"] != report["breakeven_trades"]:
			print(
				f"Warning: plotted {plotted['breakeven']} breakeven trades, "
				f"but the backtest reports {report['breakeven_trades']}."
			)
		if plotted["week_end"] != report["week_end_closes"]:
			print(
				f"Warning: plotted {plotted['week_end']} week-end closes, "
				f"but the backtest reports {report['week_end_closes']}."
			)


if __name__ == "__main__":
	main()
