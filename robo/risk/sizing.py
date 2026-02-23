"""
RoboRagazzi — Position Sizer

Calculates the total position size given:
  - Available budget (USDT)
  - Max risk percentage per trade (default 1%)
  - Reference entry price (61.8% fib — the weighted centre)
  - Stop-loss price

Formula:
    risk_usdt = budget * risk_pct / 100
    stop_distance = abs(entry_price - stop_price)
    total_size = risk_usdt / stop_distance   (in base asset units)
"""
from __future__ import annotations

from dataclasses import dataclass

from robo.core.events import Direction


@dataclass(frozen=True)
class SizeResult:
    """Output of position sizing calculation."""
    total_size:   float   # base-asset units
    risk_usdt:    float   # USDT at risk if stop is hit
    risk_pct:     float   # actual % of budget
    entry_price:  float   # reference entry (61.8% fib)
    stop_price:   float
    stop_distance: float  # |entry - stop|


def calculate_position_size(
    budget: float,
    risk_pct: float,
    entry_price: float,
    stop_price: float,
    direction: Direction,
    min_size: float = 0.0,
) -> SizeResult:
    """
    Calculate position size so that a full stop-loss equals ``risk_pct``%
    of the trading budget.

    Args:
        budget:      Total trading capital (USDT).
        risk_pct:    Max risk per trade as percentage (e.g. 1.0 = 1%).
        entry_price: Reference entry price (typically 61.8% fib level).
        stop_price:  Stop-loss price.
        direction:   LONG or SHORT — used to validate price relationship.
        min_size:    Exchange minimum order size (base asset). If calculated
                     size is below this, a ValueError is raised.

    Returns:
        SizeResult with computed size and supporting values.

    Raises:
        ValueError: If inputs are invalid (zero prices, wrong direction, etc.)
    """
    if budget <= 0:
        raise ValueError(f"Budget must be > 0, got {budget}")
    if risk_pct <= 0 or risk_pct > 100:
        raise ValueError(f"risk_pct must be in (0, 100], got {risk_pct}")
    if entry_price <= 0 or stop_price <= 0:
        raise ValueError(
            f"Prices must be > 0: entry={entry_price}, stop={stop_price}"
        )

    # Validate price relationship vs direction
    if direction == Direction.LONG and stop_price >= entry_price:
        raise ValueError(
            f"LONG: stop ({stop_price}) must be below entry ({entry_price})"
        )
    if direction == Direction.SHORT and stop_price <= entry_price:
        raise ValueError(
            f"SHORT: stop ({stop_price}) must be above entry ({entry_price})"
        )

    stop_distance = abs(entry_price - stop_price)
    risk_usdt = budget * risk_pct / 100.0
    total_size = risk_usdt / stop_distance

    if min_size > 0 and total_size < min_size:
        raise ValueError(
            f"Calculated size {total_size:.6f} is below exchange minimum "
            f"{min_size:.6f} for budget={budget}, risk={risk_pct}%, "
            f"stop_distance={stop_distance:.4f}"
        )

    return SizeResult(
        total_size=total_size,
        risk_usdt=risk_usdt,
        risk_pct=risk_pct,
        entry_price=entry_price,
        stop_price=stop_price,
        stop_distance=stop_distance,
    )
