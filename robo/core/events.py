"""
RoboRagazzi — Event Definitions
All domain events that flow through the Event Bus.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import Any, Optional


# ── Event Types ───────────────────────────────────────────────────

class EventType(Enum):
    # Market data
    CANDLE_CLOSED       = auto()   # A new OHLCV candle closed

    # Strategy pipeline
    SIGNAL_GENERATED    = auto()   # Strategy emitted a signal (stage 1+)
    SIGNAL_STAGE_PASSED = auto()   # Intermediate stage of a compound strategy confirmed
    SIGNAL_CANCELLED    = auto()   # Signal invalidated before MSS

    # MSS
    MSS_CONFIRMED       = auto()   # Market Structure Shift detected on 5min

    # Execution
    ORDERS_PLANNED      = auto()   # EntryPlanner produced 3 limit orders
    ORDERS_APPROVED     = auto()   # RiskEngine approved the plan
    ORDER_CREATED       = auto()   # Order sent to exchange
    ORDER_FILLED        = auto()   # Order fully filled
    ORDER_PARTIAL_FILL  = auto()   # Order partially filled
    ORDER_CANCELLED     = auto()   # Order cancelled

    # Position lifecycle
    POSITION_OPENED     = auto()   # First fill — position is now active
    PARTIAL_TARGET_HIT  = auto()   # 70% partial exit executed
    STOP_MOVED_BREAKEVEN = auto()  # Stop moved to breakeven after partial
    FINAL_TARGET_HIT    = auto()   # Full position closed at final target
    STOP_HIT            = auto()   # Stop loss triggered
    POSITION_CLOSED     = auto()   # Position fully closed (any reason)

    # System
    SYSTEM_ERROR        = auto()   # Unrecoverable error — requires operator attention
    HEARTBEAT           = auto()   # Periodic liveness signal


# ── Direction ─────────────────────────────────────────────────────

class Direction(Enum):
    LONG  = "long"
    SHORT = "short"

    def opposite(self) -> "Direction":
        return Direction.SHORT if self == Direction.LONG else Direction.LONG


# ── Payloads ──────────────────────────────────────────────────────

@dataclass
class CandleClosedEvent:
    pair:      str
    timeframe: str
    timestamp: datetime
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float


@dataclass
class Signal:
    """
    A trading signal emitted by a strategy.
    For compound strategies, `stage` tracks which step was just completed.
    Signal advances to MSS detection only when stage == total_stages.
    """
    strategy_name:      str
    pair:               str
    direction:          Direction
    timeframe:          str              # TF of the stage that just fired
    signal_price:       float            # close price when signal fired
    invalidation_price: float            # price that would cancel this signal
    stage:              int = 1          # current stage (1-based)
    total_stages:       int = 1          # total stages in this strategy
    rsi_value:          Optional[float] = None
    created_at:         datetime = field(default_factory=datetime.utcnow)
    metadata:           dict[str, Any] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        """True when all stages are confirmed — ready for MSS detection."""
        return self.stage >= self.total_stages


@dataclass
class MSSConfirmedEvent:
    signal:           Signal           # originating signal
    pair:             str
    direction:        Direction
    swing_high:       float            # top of the MSS structure
    swing_low:        float            # bottom of the MSS structure
    confirmed_at:     datetime = field(default_factory=datetime.utcnow)

    @property
    def range(self) -> float:
        return self.swing_high - self.swing_low


@dataclass
class OrderPlan:
    """Three scaled limit entry orders produced by EntryPlanner."""
    mss_event:          MSSConfirmedEvent
    pair:               str
    direction:          Direction

    # Entry prices (Fibonacci levels)
    price_50:           float
    price_618:          float
    price_705:          float

    # Position sizes (sum == total_size)
    size_50:            float    # 20% of total
    size_618:           float    # 40% of total
    size_705:           float    # 40% of total

    # Total
    total_size:         float

    # Risk levels
    stop_price:         float
    partial_target:     float   # 70% exit
    final_target:       float   # 3R from 61.8% entry

    # Risk validation
    max_loss_usdt:      float
    risk_pct:           float


@dataclass
class OrderEvent:
    exchange_order_id: str
    pair:              str
    direction:         Direction
    price:             float
    size:              float
    filled_size:       float
    status:            str           # open | filled | cancelled | partial
    event_type:        EventType
    timestamp:         datetime = field(default_factory=datetime.utcnow)
    metadata:          dict[str, Any] = field(default_factory=dict)
