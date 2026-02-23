# Spec Técnica — Estratégia RSI 1H

**Versão:** 1.0  
**Data:** 2026-02-22  
**Referência brainstorm:** [../brainstorm/002-estrategia-rsi-1h.md](../brainstorm/002-estrategia-rsi-1h.md)

---

## 1. Responsabilidade

O módulo `strategies/rsi_1h/` é responsável por:
1. Calcular o RSI(14) sobre candles de 1H para cada par configurado
2. Detectar quando o RSI sai de uma zona extrema (sobrecompra > 70 ou sobrevenda < 30)
3. Emitir um evento `SIGNAL_GENERATED` via Event Bus com todos os metadados necessários

Ela **não** é responsável por: detectar MSS, calcular Fibonacci, criar ordens nem gerenciar risco — esses são módulos separados.

---

## 2. Interface Herdada: `BaseStrategy`

```python
# strategies/base_strategy.py
from abc import ABC, abstractmethod
from core.events import Signal

class BaseStrategy(ABC):
    name: str           # identificador único da estratégia
    timeframe: str      # ex: "1h"
    pairs: list[str]    # pares que esta estratégia monitora

    @abstractmethod
    async def evaluate(self, pair: str, candles: list[dict]) -> Signal | None:
        """
        Avalia os candles mais recentes do par.
        Retorna um Signal se condição for atingida, None caso contrário.
        Chamado a cada CANDLE_CLOSED do timeframe desta estratégia.
        """
        ...
```

---

## 3. Dataclass Signal

```python
# core/events.py
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

class Direction(Enum):
    LONG  = "long"
    SHORT = "short"

@dataclass
class Signal:
    strategy_name: str          # ex: "rsi_1h"
    pair: str                   # ex: "BTC/USDT"
    direction: Direction
    timeframe: str              # ex: "1h"
    signal_price: float         # preço de fechamento do candle que gerou o sinal
    invalidation_price: float   # preço que invalida o sinal antes do MSS
    rsi_value: float            # valor do RSI no momento do sinal
    created_at: datetime = field(default_factory=datetime.utcnow)
    metadata: dict = field(default_factory=dict)
```

---

## 4. Implementação: `RSI1HStrategy`

```python
# strategies/rsi_1h/strategy.py
from strategies.base_strategy import BaseStrategy
from core.events import Signal, Direction
from signals.rsi_calculator import calculate_rsi
import logging

logger = logging.getLogger(__name__)

class RSI1HStrategy(BaseStrategy):
    name = "rsi_1h"
    timeframe = "1h"

    def __init__(self, config: dict):
        self.pairs: list[str] = config["pairs"]
        self.rsi_period: int  = config.get("rsi_period", 14)
        self.overbought: float = config.get("overbought_level", 70.0)
        self.oversold: float   = config.get("oversold_level", 30.0)
        # Janela de candles para calcular nível de invalidação
        # (máxima dos últimos N candles 1H para short, mínima para long)
        self.invalidation_lookback: int = config.get("invalidation_lookback", 3)
        # Estado interno: último RSI por par para detectar cruzamento
        self._last_rsi: dict[str, float] = {}

    async def evaluate(self, pair: str, candles: list[dict]) -> Signal | None:
        """
        candles: lista de dicts com keys: timestamp, open, high, low, close, volume
                 ordenados do mais antigo ao mais recente.
                 Deve conter ao menos rsi_period + 2 candles.
        """
        if len(candles) < self.rsi_period + 2:
            return None

        closes = [c["close"] for c in candles]
        rsi_series = calculate_rsi(closes, self.rsi_period)

        current_rsi  = rsi_series[-1]   # candle atual (recém fechado)
        previous_rsi = rsi_series[-2]   # candle anterior

        last_rsi = self._last_rsi.get(pair)
        self._last_rsi[pair] = current_rsi

        # --- Detecção de entrada na zona sobrecomprada (sinal SHORT) ---
        # Dispara no PRIMEIRO candle que fecha acima de overbought.
        # previous_rsi < overbought garante que é o cruzamento, não continuação.
        if previous_rsi < self.overbought and current_rsi >= self.overbought:
            invalidation = max(c["high"] for c in candles[-self.invalidation_lookback:])
            logger.info(
                f"[{self.name}] SHORT signal | {pair} | RSI={current_rsi:.2f} | "
                f"inv={invalidation}"
            )
            return Signal(
                strategy_name=self.name,
                pair=pair,
                direction=Direction.SHORT,
                timeframe=self.timeframe,
                signal_price=candles[-1]["close"],
                invalidation_price=invalidation,
                rsi_value=current_rsi,
                metadata={"previous_rsi": previous_rsi},
            )

        # --- Detecção de entrada na zona sobrevendida (sinal LONG) ---
        # Dispara no PRIMEIRO candle que fecha abaixo de oversold.
        if previous_rsi > self.oversold and current_rsi <= self.oversold:
            invalidation = min(c["low"] for c in candles[-self.invalidation_lookback:])
            logger.info(
                f"[{self.name}] LONG signal | {pair} | RSI={current_rsi:.2f} | "
                f"inv={invalidation}"
            )
            return Signal(
                strategy_name=self.name,
                pair=pair,
                direction=Direction.LONG,
                timeframe=self.timeframe,
                signal_price=candles[-1]["close"],
                invalidation_price=invalidation,
                rsi_value=current_rsi,
                metadata={"previous_rsi": previous_rsi},
            )

        return None
```

---

## 5. Cálculo do RSI

```python
# signals/rsi_calculator.py

def calculate_rsi(closes: list[float], period: int = 14) -> list[float]:
    """
    Calcula RSI de Wilder (EMA suavizada) sobre uma série de fechamentos.
    Retorna lista de tamanho len(closes) com NaN nos primeiros `period` elementos.
    """
    if len(closes) < period + 1:
        raise ValueError(f"Necessário ao menos {period + 1} closes para calcular RSI({period})")

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains  = [max(d, 0.0) for d in deltas]
    losses = [abs(min(d, 0.0)) for d in deltas]

    # Média inicial simples
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    rsi_values: list[float] = [float("nan")] * period

    if avg_loss == 0:
        rsi_values.append(100.0)
    else:
        rs = avg_gain / avg_loss
        rsi_values.append(100.0 - (100.0 / (1.0 + rs)))

    # Média de Wilder para os candles seguintes
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            rsi_values.append(100.0)
        else:
            rs = avg_gain / avg_loss
            rsi_values.append(100.0 - (100.0 / (1.0 + rs)))

    return rsi_values
```

---

## 6. Configuração (YAML)

```yaml
# config/settings.yaml
strategies:
  rsi_1h:
    enabled: true
    timeframe: "1h"
    rsi_period: 14
    overbought_level: 70
    oversold_level: 30
    invalidation_lookback: 3        # candles 1H para calcular nível de invalidação
    mss_timeout_candles_5m: 48      # timeout para MSS (48 × 5min = 4h)
    pairs:
      - "BTC/USDT:USDT"             # perpetual Bybit
      - "ETH/USDT:USDT"
```

---

## 7. Integração com o Event Bus

```python
# Dentro do StrategyEngine (strategies/strategy_engine.py)

async def on_candle_closed(self, event: CandleClosedEvent):
    for strategy in self.registry.get_by_timeframe(event.timeframe):
        if event.pair not in strategy.pairs:
            continue
        candles = await self.ohlcv_store.get(event.pair, event.timeframe, limit=100)
        signal = await strategy.evaluate(event.pair, candles)
        if signal:
            await self.event_bus.publish(
                EventType.SIGNAL_GENERATED,
                payload=signal
            )
```

---

## 8. Testes Unitários Esperados

| Teste | Descrição |
|---|---|
| `test_rsi_calculation_matches_known_values` | Valida RSI contra valores calculados manualmente ou por pandas-ta |
| `test_rsi_signal_short_on_entry_overbought` | RSI vai de 68 → 72: deve emitir Signal SHORT (cruzou acima de 70) |
| `test_rsi_no_signal_continuation_overbought` | RSI vai de 75 → 78: já estava na zona, não deve reeditar sinal |
| `test_rsi_signal_long_on_entry_oversold` | RSI vai de 32 → 28: deve emitir Signal LONG (cruzou abaixo de 30) |
| `test_rsi_no_signal_continuation_oversold` | RSI vai de 25 → 22: já estava na zona, não deve reeditar sinal |
| `test_rsi_no_signal_neutral_zone` | RSI vai de 55 → 60: não deve emitir sinal |
| `test_invalidation_price_short_is_max_high` | Para SHORT, `invalidation_price` = max dos últimos N highs |
| `test_invalidation_price_long_is_min_low` | Para LONG, `invalidation_price` = min dos últimos N lows |
| `test_insufficient_candles_returns_none` | Menos de period+2 candles → retorna None sem erro |

---

## 9. Dependências de Módulos

```
RSI1HStrategy
    ├── BaseStrategy              (strategies/base_strategy.py)
    ├── Signal, Direction         (core/events.py)
    ├── calculate_rsi             (signals/rsi_calculator.py)
    └── OHLCVStore.get()          (market_data/ohlcv_store.py)  [via StrategyEngine]
```

---

*Versão: 1.0 | Data: 2026-02-22*
