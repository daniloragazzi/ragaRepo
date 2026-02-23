"""
RoboRagazzi — Fibonacci Entry Calculator

Calculates scaled entry prices and stop levels from an MSS structure.

Given the swing range from an MSS confirmation:
  - For LONG:  entries are retracements DOWN from swing_high toward swing_low
    (price pulls back into the fib zone before continuing up)
  - For SHORT: entries are retracements UP from swing_low toward swing_high
    (price pulls back into the fib zone before continuing down)

Entry levels:
  50.0% retracement → 20% of position size
  61.8% retracement → 40% of position size
  70.5% retracement → 40% of position size

Stop loss:
  LONG  → below swing_low  (the bottom of the MSS structure)
  SHORT → above swing_high (the top of the MSS structure)
"""
from __future__ import annotations

from dataclasses import dataclass

from robo.core.events import Direction


@dataclass(frozen=True)
class FibLevels:
    """Computed Fibonacci entry levels and stop price."""
    direction:    Direction
    swing_high:   float
    swing_low:    float

    # Entry prices
    price_50:     float     # 50.0% retracement
    price_618:    float     # 61.8% retracement
    price_705:    float     # 70.5% retracement

    # Stop loss
    stop_price:   float


def calculate_fib_levels(
    direction: Direction,
    swing_high: float,
    swing_low: float,
) -> FibLevels:
    """
    Calculate Fibonacci retracement entry levels from an MSS swing range.

    Args:
        direction: LONG or SHORT
        swing_high: Top of the MSS structure
        swing_low: Bottom of the MSS structure

    Returns:
        FibLevels with computed prices.

    Raises:
        ValueError: If swing_high <= swing_low.
    """
    if swing_high <= swing_low:
        raise ValueError(
            f"Invalid swing range: high={swing_high} must be > low={swing_low}"
        )

    rng = swing_high - swing_low

    if direction == Direction.LONG:
        # LONG: price retraces DOWN from swing_high
        # 50% retracement   = swing_high - 0.50 * range
        # 61.8% retracement = swing_high - 0.618 * range
        # 70.5% retracement = swing_high - 0.705 * range
        # Stop = below swing_low
        price_50 = swing_high - 0.500 * rng
        price_618 = swing_high - 0.618 * rng
        price_705 = swing_high - 0.705 * rng
        stop_price = swing_low

    else:  # SHORT
        # SHORT: price retraces UP from swing_low
        # 50% retracement   = swing_low + 0.50 * range
        # 61.8% retracement = swing_low + 0.618 * range
        # 70.5% retracement = swing_low + 0.705 * range
        # Stop = above swing_high
        price_50 = swing_low + 0.500 * rng
        price_618 = swing_low + 0.618 * rng
        price_705 = swing_low + 0.705 * rng
        stop_price = swing_high

    return FibLevels(
        direction=direction,
        swing_high=swing_high,
        swing_low=swing_low,
        price_50=price_50,
        price_618=price_618,
        price_705=price_705,
        stop_price=stop_price,
    )
