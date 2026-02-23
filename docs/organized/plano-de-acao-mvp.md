# Plano de Ação — MVP do Robô de Trade

**Versão:** 1.0  
**Data:** 2026-02-22  
**Referência PRD:** [RoboRagazzi.prd](RoboRagazzi.prd)  
**Referência Brainstorm:** [../brainstorm/001-arquitetura-inicial.md](../brainstorm/001-arquitetura-inicial.md)

---

## Visão Geral das Fases

```
FASE 1 (MVP — paper trading, uma estratégia)
  ├── Sprint 1: Fundação
  ├── Sprint 2: Dados de Mercado
  ├── Sprint 3: Estratégia + MSS
  ├── Sprint 4: Execução + Risk
  ├── Sprint 5: Paper Trading + Notificações
  └── Sprint 6: Integração + Testes End-to-End

FASE 2 (Pré go-live — estratégias adicionais, pré-requisito para capital real)
  └── Sprint 7: Estratégias Adicionais + Backtesting

FASE 3 (Expansão de infra)
  ├── Multi-exchange CEX
  ├── DEX / Swap
  ├── Migração TimescaleDB
  └── Dashboard Web
```

---

## Sprint 1 — Fundação do Projeto

**Objetivo:** Ter o esqueleto do projeto funcionando com configuração, logging, event bus e estrutura de banco de dados.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S1-01 | Criar estrutura de diretórios do projeto Python | — | Baixa | — |
| S1-02 | Configurar `pyproject.toml` com dependências iniciais | — | Baixa | S1-01 |
| S1-03 | Implementar sistema de configuração (YAML + .env) | `core/config.py` | Média | S1-01 |
| S1-04 | Implementar logging estruturado | `core/logger.py` | Baixa | S1-03 |
| S1-05 | Implementar Event Bus assíncrono (asyncio) | `core/event_bus.py` | Média | S1-04 |
| S1-06 | Definir todos os tipos de eventos do sistema | `core/events.py` | Média | S1-05 |
| S1-07 | Implementar modelos SQLAlchemy + migrations SQLite | `persistence/models.py` | Alta | S1-03 |
| S1-08 | Implementar repositórios base (OHLCV, Orders, Positions) | `persistence/` | Média | S1-07 |
| S1-09 | Escrever testes unitários para Event Bus e Config | `tests/` | Média | S1-05, S1-03 |

---

## Sprint 2 — Dados de Mercado

**Objetivo:** Coletar candles em tempo real via WebSocket da Bybit, persistir e disponibilizar para os módulos internos.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S2-01 | Implementar Bybit adapter (CCXT Pro — WebSocket) | `exchanges/cex/bybit_adapter.py` | Alta | S1-05 |
| S2-02 | Implementar OHLCVStore (cache em memória por par/TF) | `market_data/ohlcv_store.py` | Média | S1-07 |
| S2-03 | Implementar candle aggregator (resampling de TFs) | `market_data/candle_aggregator.py` | Média | S2-02 |
| S2-04 | Emitir evento `CANDLE_CLOSED` no Event Bus por timeframe | `market_data/feeds/` | Baixa | S1-05, S2-01 |
| S2-05 | Persistir candles históricos no SQLite | `persistence/ohlcv_repository.py` | Baixa | S1-08, S2-01 |
| S2-06 | Reconexão automática em caso de queda de WebSocket | `exchanges/cex/bybit_adapter.py` | Alta | S2-01 |
| S2-07 | Testes de integração do feed de dados | `tests/` | Média | S2-01 a S2-05 |

---

## Sprint 3 — Estratégia e Detecção de MSS

**Objetivo:** Implementar a primeira estratégia de sinal em TF alto e o detector de MSS no 5min.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S3-01 | Definir e documentar a primeira estratégia de sinal | `docs/brainstorm/` | Média | S2 concluído |
| S3-02 | Implementar interface `BaseStrategy` | `strategies/base_strategy.py` | Baixa | S1-05 |
| S3-03 | Implementar `StrategyRegistry` | `strategies/strategy_registry.py` | Baixa | S3-02 |
| S3-04 | Implementar primeira estratégia concreta | `strategies/[nome]/` | Alta | S3-02, S2-04 |
| S3-05 | Implementar `SignalManager` (gerencia sinais aguardando MSS) | `signals/signal_manager.py` | Média | S1-05, S3-02 |
| S3-06 | Implementar detecção de swing high/low | `signals/mss_detector.py` | Alta | S2-02 |
| S3-07 | Implementar lógica de quebra de estrutura (MSS) | `signals/mss_detector.py` | Alta | S3-06 |
| S3-08 | Implementar `FibonacciCalculator` (50%, 61.8%, 70.5%) | `signals/fibonacci.py` | Média | S3-07 |
| S3-09 | Emitir evento `MSS_CONFIRMED` com range e direção | `signals/mss_detector.py` | Baixa | S3-07 |
| S3-10 | Testes unitários do MSS Detector e Fibonacci | `tests/` | Alta | S3-06 a S3-08 |

---

## Sprint 4 — Execução e Gestão de Risco

**Objetivo:** Calcular tamanho de posição, criar ordens escalonadas e gerenciar alvos e stops.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S4-01 | Implementar `PositionSizer` (cálculo pelo 1% do budget) | `risk/sizing.py` | Alta | S3-08 |
| S4-02 | Implementar `BudgetManager` (controle de capital e exposição) | `risk/budget_manager.py` | Média | S1-07 |
| S4-03 | Implementar `RiskEngine` (validação e aprovação) | `risk/risk_engine.py` | Alta | S4-01, S4-02 |
| S4-04 | Implementar `EntryPlanner` (preços + tamanhos das 3 ordens) | `execution/entry_planner.py` | Alta | S3-08, S4-01 |
| S4-05 | Implementar `OrderManager` (CRUD de ordens na Bybit) | `execution/order_manager.py` | Alta | S2-01 |
| S4-06 | Implementar `PositionTracker` (estado da posição por par) | `execution/position_tracker.py` | Alta | S1-07, S4-05 |
| S4-07 | Implementar `ExitManager` (parcial, alvo final, breakeven) | `execution/exit_manager.py` | Alta | S4-05, S4-06 |
| S4-08 | Lógica de mover stop para breakeven após parcial | `execution/exit_manager.py` | Média | S4-07 |
| S4-09 | Recuperação de estado de posições abertas no restart | `execution/position_tracker.py` | Alta | S4-06 |
| S4-10 | Testes unitários de Risk Engine e Position Sizer | `tests/` | Alta | S4-01 a S4-03 |

---

## Sprint 5 — Paper Trading e Notificações

**Objetivo:** Modo de simulação completo e canal de notificações via Telegram.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S5-01 | Implementar `PaperExchange` (simula balance e API) | `paper_trading/paper_exchange.py` | Alta | S4-05 |
| S5-02 | Implementar `PaperFillSimulator` (simula fills por preço) | `paper_trading/paper_fill_simulator.py` | Alta | S5-01, S2-02 |
| S5-03 | Integrar paper trading com toda a pilha de execução | `paper_trading/` | Alta | S5-01, S5-02 |
| S5-04 | Persistir trades e métricas de paper trading | `persistence/` | Média | S1-07 |
| S5-05 | Implementar `TelegramNotifier` (eventos principais) | `notifications/telegram_notifier.py` | Média | S1-05 |
| S5-06 | Mapeamento de eventos do sistema para mensagens Telegram | `notifications/telegram_notifier.py` | Média | S5-05 |
| S5-07 | Testes de ponta a ponta em modo paper trading | `tests/` | Alta | S5-01 a S5-04 |

---

## Sprint 7 — Estratégias Adicionais (Pré-requisito para Go-Live em Produção)

**Objetivo:** Desenvolver, documentar e validar em paper trading um conjunto de estratégias antes de operar capital real. Inclui suporte completo a estratégias compostas (cadeia de sinais em múltiplos TFs).

> **Regra:** Nenhuma estratégia opera capital real antes de ter paper trading aprovado com amostra estatística mínima (a definir: sugestão 30+ trades).

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S7-01 | Implementar `SignalStage` e suporte a estratégias compostas no `SignalManager` | `signals/signal_manager.py` | Alta | S3 concluído |
| S7-02 | Documentar e implementar: RSI 1H + captura de liquidez 15M (estratégia composta) | `strategies/rsi_liq_15m/` | Alta | S7-01 |
| S7-03 | Implementar detector de captura de liquidez no 15M | `signals/liquidity_sweep_detector.py` | Alta | S2 concluído |
| S7-04 | Backtesting engine básico (replay de candles históricos) | `backtesting/` | Alta | S3, S4 concluídos |
| S7-05 | Validar RSI 1H simples em backtest + paper trading | — | Média | S7-04, S5 concluídos |
| S7-06 | Validar RSI 1H + liquidez 15M em backtest + paper trading | — | Média | S7-02, S7-04 |
| S7-07 | Definir e documentar 3ª estratégia (a decidir) | `docs/brainstorm/` | Média | — |
| S7-08 | Métricas comparativas por estratégia (win rate, R:R médio, max drawdown) | `persistence/` | Média | S7-05, S7-06 |
| S7-09 | Critérios de aprovação de estratégia para produção (definidos e documentados) | `docs/organized/` | Baixa | S7-08 |

---

## Sprint 6 — Integração, Hardening e Go-Live

**Objetivo:** Testes de integração completos, revisão de segurança e primeiro run em produção com capital mínimo.

### Tarefas

| ID | Tarefa | Módulo | Complexidade | Dependências |
|---|---|---|---|---|
| S6-01 | Teste integrado ponta a ponta com dados reais (paper mode) | `tests/` | Alta | Sprints 1-5 |
| S6-02 | Revisão de segurança (credenciais, validações, logs) | — | Alta | S6-01 |
| S6-03 | Configuração de ambiente de produção (Docker) | `infra/` | Média | S6-02 |
| S6-04 | Runbook de operação (deploy, restart, intervenção manual) | `docs/organized/` | Média | S6-03 |
| S6-05 | Run piloto com capital mínimo na Bybit | — | Alta | S6-03 |
| S6-06 | Monitoramento e ajuste fino pós-go-live | — | Contínua | S6-05 |

---

## Questões Pendentes (bloqueiam sprints futuras)

| ID | Questão | Impacto | Sprint afetada |
|---|---|---|---|
| Q-02 | Interface de monitoramento: Telegram interativo ou terminal rico? | Médio | S5 |
| Q-03 | Limite de operações simultâneas abertas? | Médio | S4 |
| Q-04 | Gestão de posições cross-exchange (futuro DEX)? | Baixo | Fase 3 |
| Q-05 | Qual a 3ª estratégia a implementar na Sprint 7? | Médio | S7 |
| Q-06 | Critério mínimo de aprovação de estratégia para produção (nº de trades, win rate mín.)? | Alto | S7, Go-live |

---

*Versão: 1.0 | Data: 2026-02-22*
