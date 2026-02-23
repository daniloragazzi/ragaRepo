"""
RoboRagazzi — RSI Calculator (Wilder's Smoothed EMA)

Pure-Python RSI implementation — no pandas dependency.
"""
from __future__ import annotations

import math


def calculate_rsi(closes: list[float], period: int = 14) -> list[float]:
    """
    Calculate RSI using Wilder's smoothed moving average.

    Args:
        closes: List of close prices in chronological order (oldest first).
        period: RSI lookback period (default 14).

    Returns:
        List of RSI values, same length as ``closes``.
        First ``period`` values are NaN (insufficient data).

    Raises:
        ValueError: If fewer than ``period + 1`` closes are provided.
    """
    if len(closes) < period + 1:
        raise ValueError(
            f"Need at least {period + 1} closes for RSI({period}), "
            f"got {len(closes)}."
        )

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [abs(min(d, 0.0)) for d in deltas]

    # Initial simple average
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    rsi_values: list[float] = [float("nan")] * period

    # First RSI value
    if avg_loss == 0:
        rsi_values.append(100.0)
    else:
        rs = avg_gain / avg_loss
        rsi_values.append(100.0 - (100.0 / (1.0 + rs)))

    # Wilder's smoothed average for subsequent values
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

        if avg_loss == 0:
            rsi_values.append(100.0)
        else:
            rs = avg_gain / avg_loss
            rsi_values.append(100.0 - (100.0 / (1.0 + rs)))

    return rsi_values
