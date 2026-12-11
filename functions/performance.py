"""Summaries of closed simulated trades."""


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
