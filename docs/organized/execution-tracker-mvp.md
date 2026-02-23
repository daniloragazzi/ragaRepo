# Execution Tracker — MVP do Robô de Trade

**Versão:** 2.2  
**Data:** 2026-02-22  
**Referência:** [plano-de-acao-mvp.md](plano-de-acao-mvp.md)

---

## Legenda de Status

| Símbolo | Status |
|---|---|
| ⬜ | Não iniciado |
| 🔵 | Em progresso |
| ✅ | Concluído |
| ❌ | Bloqueado |
| ⏸️ | Em pausa / depende de decisão |

---

## Sprint 1 — Fundação do Projeto

**Status Geral:** ✅ Concluído  
**Progresso:** 9/9 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S1-01 | Criar estrutura de diretórios | ✅ | — | 2026-02-22 | 2026-02-22 | `robo/` com todos os sub-pacotes |
| S1-02 | Configurar `pyproject.toml` | ✅ | — | 2026-02-22 | 2026-02-22 | Python 3.9+, deps declaradas |
| S1-03 | Sistema de configuração YAML+.env | ✅ | — | 2026-02-22 | 2026-02-22 | `core/config.py`, `config/settings.yaml`, `.env.example` |
| S1-04 | Logging estruturado | ✅ | — | 2026-02-22 | 2026-02-22 | `core/logger.py` — texto ou JSON |
| S1-05 | Event Bus asyncio | ✅ | — | 2026-02-22 | 2026-02-22 | `core/event_bus.py` — pub/sub com isolamento de erros |
| S1-06 | Tipos de eventos do sistema | ✅ | — | 2026-02-22 | 2026-02-22 | `core/events.py` — EventType, Direction, Signal, payloads |
| S1-07 | Modelos SQLAlchemy + SQLite | ✅ | — | 2026-02-22 | 2026-02-22 | `persistence/models.py` — OHLCV, Signal, Order, Position |
| S1-08 | Repositórios base | ✅ | — | 2026-02-22 | 2026-02-22 | `ohlcv_repository.py`, `order_repository.py`, `position_repository.py` |
| S1-09 | Testes: Event Bus + Config | ✅ | — | 2026-02-22 | 2026-02-22 | 16/16 testes passando |

---

## Sprint 2 — Dados de Mercado

**Status Geral:** ✅ Concluído  
**Progresso:** 7/7 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S2-01 | Bybit adapter CCXT Pro WebSocket | ✅ | — | 2026-02-22 | 2026-02-22 | `exchanges/base_adapter.py` (ABC) + `exchanges/cex/bybit_adapter.py` (CCXT Pro) |
| S2-02 | OHLCVStore (cache em memória) | ✅ | — | 2026-02-22 | 2026-02-22 | `market_data/ohlcv_store.py` — ring buffer + close detection |
| S2-03 | Candle aggregator (resampling TFs) | ✅ | — | 2026-02-22 | 2026-02-22 | `market_data/candle_aggregator.py` — TF utils + aggregation |
| S2-04 | Evento `CANDLE_CLOSED` por TF | ✅ | — | 2026-02-22 | 2026-02-22 | `market_data/feed_manager.py` — detecta close e emite via EventBus |
| S2-05 | Persistência de candles históricos | ✅ | — | 2026-02-22 | 2026-02-22 | Callback de persistência integrado no FeedManager → OHLCVRepository |
| S2-06 | Reconexão automática WebSocket | ✅ | — | 2026-02-22 | 2026-02-22 | Exponential backoff no BybitAdapter.watch_ohlcv() |
| S2-07 | Testes integração feed de dados | ✅ | — | 2026-02-22 | 2026-02-22 | 39 novos testes (OHLCVStore + Aggregator + FeedManager), 55/55 total |

---

## Sprint 3 — Estratégia e MSS

**Status Geral:** ✅ Concluído  
**Progresso:** 10/10 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S3-01 | Definir e documentar primeira estratégia | ✅ | — | 2026-02-22 | 2026-02-22 | RSI(14) 1H sobrecompra/sobrevenda — ver brainstorm 002 e tech-spec-rsi-strategy.md |
| S3-02 | Interface `BaseStrategy` | ✅ | — | 2026-02-22 | 2026-02-22 | `strategies/base_strategy.py` — ABC com evaluate() |
| S3-03 | `StrategyRegistry` | ✅ | — | 2026-02-22 | 2026-02-22 | `strategies/strategy_engine.py` — register/lookup por nome e TF |
| S3-04 | Primeira estratégia concreta | ✅ | — | 2026-02-22 | 2026-02-22 | `strategies/rsi_1h/strategy.py` — RSI crossover into extreme zones |
| S3-05 | `SignalManager` | ✅ | — | 2026-02-22 | 2026-02-22 | `signals/signal_manager.py` — lifecycle: register, timeout, price invalidation |
| S3-06 | Detecção swing high/low | ✅ | — | 2026-02-22 | 2026-02-22 | `signals/mss_detector.py` — find_swing_high/low com lookback configurável |
| S3-07 | Lógica de quebra de estrutura MSS | ✅ | — | 2026-02-22 | 2026-02-22 | `signals/mss_detector.py` — MSSDetector com prevenção de duplicatas |
| S3-08 | `FibonacciCalculator` (50/61.8/70.5%) | ✅ | — | 2026-02-22 | 2026-02-22 | `signals/fibonacci.py` — FibLevels dataclass, LONG retrace down / SHORT retrace up |
| S3-09 | Evento `MSS_CONFIRMED` | ✅ | — | 2026-02-22 | 2026-02-22 | StrategyEngine + SignalManager + MSSDetector wired in main.py |
| S3-10 | Testes MSS Detector + Fibonacci | ✅ | — | 2026-02-22 | 2026-02-22 | 60 novos testes (RSI calc 10, RSI strategy 9, signals 10, MSS 12, fib 10, engine 11). 115/115 total |

---

## Sprint 4 — Execução e Gestão de Risco

**Status Geral:** ✅ Concluído  
**Progresso:** 10/10 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S4-01 | `PositionSizer` (1% budget) | ✅ | — | 2026-02-22 | 2026-02-22 | `risk/sizing.py` — calcula size via stop distance + 1% risk |
| S4-02 | `BudgetManager` | ✅ | — | 2026-02-22 | 2026-02-22 | `risk/budget_manager.py` — reserve/release/adjust capital |
| S4-03 | `RiskEngine` (gatekeeper) | ✅ | — | 2026-02-22 | 2026-02-22 | `risk/risk_engine.py` — validates plans: budget, positions, risk %, price sanity |
| S4-04 | `EntryPlanner` (3 ordens + tamanhos) | ✅ | — | 2026-02-22 | 2026-02-22 | `execution/entry_planner.py` — MSS→OrderPlan com fib levels, sizing, targets |
| S4-05 | `OrderManager` (CRUD Bybit) | ✅ | — | 2026-02-22 | 2026-02-22 | `execution/order_manager.py` — limit/stop/cancel via ExchangeAdapter |
| S4-06 | `PositionTracker` | ✅ | — | 2026-02-22 | 2026-02-22 | `execution/position_tracker.py` — estado in-memory, avg entry, PnL, fill processing |
| S4-07 | `ExitManager` (parcial + alvo final) | ✅ | — | 2026-02-22 | 2026-02-22 | `execution/exit_manager.py` — SL + partial TP (70%) + final TP (3R) |
| S4-08 | Move stop → breakeven após parcial | ✅ | — | 2026-02-22 | 2026-02-22 | Integrado no ExitManager._on_partial_target_hit() |
| S4-09 | Recuperação de posições no restart | ✅ | — | 2026-02-22 | 2026-02-22 | PositionTracker.restore_position() + ExchangeAdapter (order/balance methods) |
| S4-10 | Testes Risk Engine + PositionSizer | ✅ | — | 2026-02-22 | 2026-02-22 | 58 novos testes (sizer 11, budget 14, risk 10, planner 8, tracker 8, orders+exit 7). 173/173 total |

---

## Sprint 5 — Paper Trading, Dashboard e Notificações

**Status Geral:** ✅ Concluído  
**Progresso:** 9/9 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S5-01 | `PaperExchange` (ExchangeAdapter in-memory) | ✅ | — | 2026-02-22 | 2026-02-22 | `paper_trading/paper_exchange.py` — ordens limit/stop, balance virtual, fill sync |
| S5-02 | `PaperFillSimulator` | ✅ | — | 2026-02-22 | 2026-02-22 | `paper_trading/paper_fill_simulator.py` — fill via candle high/low, filtro pair+TF |
| S5-03 | Integração paper trading com pilha | ✅ | — | 2026-02-22 | 2026-02-22 | `main.py` — data_adapter (real candles) + trading_adapter (paper/live) |
| S5-04 | Persistência métricas paper trading | ✅ | — | 2026-02-22 | 2026-02-22 | `persistence/trade_persistence.py` — win rate, profit factor, max drawdown, equity curve |
| S5-05 | Dashboard backend (FastAPI) | ✅ | — | 2026-02-22 | 2026-02-22 | `dashboard/server.py` — REST + WebSocket push, 12 event types, port 8080 |
| S5-06 | Dashboard frontend (TradingView Charts) | ✅ | — | 2026-02-22 | 2026-02-22 | `dashboard/static/index.html` — candlestick, markers, positions, events, dark theme |
| S5-07 | `TelegramNotifier` | ✅ | — | 2026-02-22 | 2026-02-22 | `notifications/telegram_notifier.py` — Markdown messages, auto-disable if no token |
| S5-08 | Mapeamento eventos → mensagens TG | ✅ | — | 2026-02-22 | 2026-02-22 | 6 eventos: SIGNAL, MSS, POSITION_OPENED/CLOSED, PARTIAL_TARGET, SYSTEM_ERROR |
| S5-09 | Testes Sprint 5 | ✅ | — | 2026-02-22 | 2026-02-22 | 45 novos testes (paper_exchange 18, fill_sim 11, dashboard 8, telegram 9). 218/218 total |

---

## Sprint 7 — Estratégias Adicionais (Pré-requisito para Go-Live)

**Status Geral:** 🔵 Em progresso  
**Progresso:** 2/9 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S7-01 | `SignalStage` + compostas no `SignalManager` | ⬜ | — | — | — | — |
| S7-02 | RSI 1H + liquidez 15M (composta) | ⬜ | — | — | — | — |
| S7-03 | Detector de captura de liquidez 15M | ⬜ | — | — | — | — |
| S7-04 | Backtesting engine básico | ✅ | — | 2026-02-22 | 2026-02-22 | `backtesting/` — engine, data_feed, result, reporter, CLI, HTML report (TradingView Charts + multi-TF + RSI + equity). Sim-time tracking + event capture. 26 testes. |
| S7-05 | Validar RSI 1H simples (backtest + paper) | 🔵 | — | 2026-02-22 | — | Backtest executado: BTC/USDT 1 ano, $10K, 65 trades, 63.1% WR, +$715.24 (+7.15%), PF 1.39, Sharpe 1.81, MaxDD 5.41%. |
| S7-06 | Validar RSI 1H + liquidez 15M (backtest + paper) | ⬜ | — | — | — | — |
| S7-07 | Definir 3ª estratégia | ⏸️ | — | — | — | Aguarda Q-05 |
| S7-08 | Métricas comparativas por estratégia | ✅ | — | 2026-02-22 | 2026-02-22 | backtest_btc.py roda ambos modos e gera tabela comparativa |
| S7-09 | Critérios de aprovação para produção | ⏸️ | — | — | — | Aguarda Q-06 |

---

## Sprint 6 — Integração e Go-Live

**Status Geral:** ⬜ Não iniciado  
**Progresso:** 0/6 tarefas

| ID | Tarefa | Status | Responsável | Data início | Data fim | Notas |
|---|---|---|---|---|---|---|
| S6-01 | Teste integrado ponta a ponta | ⬜ | — | — | — | — |
| S6-02 | Revisão de segurança | ⬜ | — | — | — | — |
| S6-03 | Docker / ambiente produção | ⬜ | — | — | — | — |
| S6-04 | Runbook de operação | ⬜ | — | — | — | — |
| S6-05 | Run piloto capital mínimo | ⬜ | — | — | — | — |
| S6-06 | Monitoramento pós-go-live | ⬜ | — | — | — | — |

---

## Questões Pendentes

| ID | Questão | Status | Resolução |
|---|---|---|---|
| Q-01 | Qual a primeira estratégia de sinal? | ✅ Resolvido | RSI(14) saída de sobrecompra/sobrevenda no 1H — ver [brainstorm 002](../brainstorm/002-estrategia-rsi-1h.md) |
| Q-02 | Interface de monitoramento (Telegram vs terminal)? | ✅ Resolvido | Web Dashboard (FastAPI + TradingView Charts) + Telegram. Ambos implementados Sprint 5. |
| Q-03 | Limite de operações simultâneas? | ⏸️ Em aberto | — |
| Q-04 | Gestão de posições cross-exchange (futuro DEX)? | ⏸️ Em aberto | Fase 3 |
| Q-05 | Qual a 3ª estratégia a implementar na Sprint 7? | ⏸️ Em aberto | — |
| Q-06 | Critério mínimo de aprovação para produção (nº trades, win rate mínimo)? | ⏸️ Em aberto | — |

---

## Histórico de Atualizações

| Data | Versão | Descrição |
|---|---|---|
| 2026-02-22 | 1.0 | Criação inicial do tracker com sprints 1-6 |
| 2026-02-22 | 1.1 | Q-01 resolvido: RSI 1H. S3-01 concluído. Spec técnica criada. |
| 2026-02-22 | 1.2 | Sprint 7 adicionada (estratégias adicionais pré go-live). Fases reestruturadas. Q-05 e Q-06 abertas. |
| 2026-02-22 | 1.3 | **Sprint 1 concluída.** 16/16 testes passando. Estrutura do projeto criada. |
| 2026-02-22 | 1.4 | Auditoria de pacotes e código (model switch Opus 4.6). Correções: config path, Py3.9 compat, imports. pandas/alembic/aiohttp removidos. |
| 2026-02-22 | 1.5 | **Sprint 2 concluída.** ExchangeAdapter ABC, BybitAdapter (CCXT Pro WS + REST), OHLCVStore, CandleAggregator, FeedManager. 55/55 testes. main.py integrado. |
| 2026-02-22 | 1.6 | **Sprint 3 concluída.** BaseStrategy, StrategyRegistry, RSI1HStrategy, SignalManager, MSSDetector (swing + structure break), FibonacciCalculator, StrategyEngine. RSI calculator puro Python (Wilder). 115/115 testes. main.py atualizado. |
| 2026-02-22 | 1.7 | **Sprint 4 concluída.** PositionSizer, BudgetManager, RiskEngine, EntryPlanner, OrderManager, PositionTracker, ExitManager, ExecutionCoordinator. ExchangeAdapter ABC + BybitAdapter estendidos com order methods. 173/173 testes. main.py integrado. |
| 2026-02-22 | 1.8 | **Sprint 5 concluída.** PaperExchange, PaperFillSimulator, TradePersistence, DashboardServer (FastAPI + TradingView Charts), TelegramNotifier. 218/218 testes. |
| 2026-02-22 | 1.9 | **Sprint 7 (parcial) — Backtesting engine.** BacktestEngine (replay via EventBus + drain_queue), BacktestDataFeed (paginated REST + multi-TF + warmup), BacktestResult (metrics + Sharpe + drawdown), BacktestReporter, CLI (`python -m robo.backtesting`). 244/244 testes. |
| 2026-02-22 | 1.8 | **Sprint 5 concluída.** PaperExchange, PaperFillSimulator, TradePersistence, DashboardServer (FastAPI + TradingView Lightweight Charts), TelegramNotifier. Dual-adapter architecture (data vs trading). 218/218 testes. |
| 2026-02-22 | 2.0 | **Backtest visual interativo.** html_report.py (TradingView Lightweight Charts, multi-TF 5m/15m/30m/1h/4h/1d, RSI sub-chart, markers Entry/Exit/Signal/MSS, equity curve, trade log). Sim-time + event tracking em engine.py. backtest_btc.py (runner). 244/244 testes. |
| 2026-02-22 | 2.1 | **Fix fill-routing bug.** 2 bugs corrigidos: (1) PositionTracker agora valida ownership de order_id em entry/exit fills — ordens stale de posições anteriores são ignoradas. (2) OrderManager agora envia `metadata={"role": role}` em ORDER_CREATED, permitindo ExecCoordinator linkar entry_order_ids corretamente. Backtest corrigido: 65 trades, +$715.24 (+7.15%), PF 1.39, Sharpe 1.81. 244/244 testes. |
| 2026-02-22 | 2.2 | **Nova estratégia single_618.** EntryPlannerSingle (100% @ 61.8%, TP @ 1R), ExitManagerSingle (SL + 1 TP, sem parcial/breakeven). BacktestEngine: param `entry_mode` ("scaled" ou "single_618"). OrderManager: skip zero-size entries. backtest_btc.py: roda ambos modos side-by-side com tabela comparativa + 2 HTML reports. Resultado single_618: 65 trades, -$100 (-1%), WR 49.2%, PF 0.97. Scaled vence neste período. 260/260 testes. |

---

*Versão: 2.2 | Data: 2026-02-22*
