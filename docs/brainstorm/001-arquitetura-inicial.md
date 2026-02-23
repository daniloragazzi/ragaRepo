# Brainstorm 001 — Discussão de Arquitetura Inicial

**Data:** 2026-02-22  
**Status:** Em discussão  
**Participantes:** Equipe de projeto

---

## Contexto

Estamos iniciando o desenvolvimento de um robô de trade de criptomoedas com as seguintes características macro:

- **Multi-estratégia**: diversas estratégias de sinal em timeframes maiores (≥1H)
- **Multi-exchange**: suporte a corretoras centralizadas (CEX) e redes descentralizadas (DEX/swap)
- **Execução padronizada**: toda entrada, independente da estratégia de sinal, obedece o fluxo de MSS no 5min + entradas escalonadas em Fibonacci (50% / 61.8% / 70.5%)
- **Gestão de risco rígida**: perda máxima de 1% do budget por operação

---

## Resumo do Comportamento de Entrada

```
Sinal (TF ≥ 1H)
    └─> Aguarda MSS no 5min
            └─> Marca Fibonacci do movimento MSS
                    ├─> Ordem 1 @ 50%   → 20% do tamanho da mão
                    ├─> Ordem 2 @ 61.8% → 40% do tamanho da mão
                    └─> Ordem 3 @ 70.5% → 40% do tamanho da mão
                            ├─> Stop: topo/fundo do MSS (risco total ≤ 1% budget)
                            ├─> Parcial (70% posição): logo abaixo/acima da ponta do MSS
                            └─> Alvo Final: 3x o stop calculado a partir do entry @ 61.8%
                                    └─> Se parcial atingida: mover stop para breakeven
```

---

## Eixos de Decisão de Arquitetura

### 1. Linguagem Principal

| Opção | Prós | Contras |
|---|---|---|
| **Python** | Ecossistema rico (CCXT, pandas-ta, web3.py), rápido prototipagem, IA/ML fácil de integrar | GIL limita paralelismo real, latência relativamente maior |
| **TypeScript/Node.js** | Assíncrono nativo, bom suporte WebSocket, familiaridade web3 (ethers.js) | Ecosystem de análise técnica menos maduro |
| **Rust** | Máxima performance, segurança de memória | Curva de aprendizado alta, prototipagem lenta |
| **Python + Rust core** | Melhor dos dois mundos — Python para lógica, Rust para hot path via PyO3 | Complexidade adicional |

**Recomendação inicial:** Python como linguagem principal. O ecossistema (CCXT, pandas-ta, web3.py, SQLAlchemy) é amplamente testado em produção para bots de trade. Performance crítica pode ser otimizada pontualmente com asyncio e, se necessário, extensões Rust/C posteriores.

---

### 2. Padrão de Arquitetura

#### Opção A — Monolito Modular (Recomendada para fase inicial)
```
┌─────────────────────────────────────────────────────┐
│                   ROBO CORE                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────────────┐  │
│  │  Market  │  │ Strategy │  │  Execution       │  │
│  │  Data    │→ │  Engine  │→ │  Engine          │  │
│  │  Feed    │  │          │  │  (MSS+Fib+Orders)│  │
│  └──────────┘  └──────────┘  └──────────────────┘  │
│  ┌──────────┐  ┌──────────┐  ┌──────────────────┐  │
│  │  Risk    │  │ Exchange │  │  Persistence     │  │
│  │  Manager │  │ Adapters │  │  Layer           │  │
│  └──────────┘  └──────────┘  └──────────────────┘  │
└─────────────────────────────────────────────────────┘
```
- Comunicação interna via Event Bus assíncrono (asyncio + eventos internos ou Redis Streams)
- Facilita testes, deploy simples (single process ou Docker)
- Evolui naturalmente para microserviços se necessário

#### Opção B — Microserviços desde o início
- Maior complexidade operacional
- Faz mais sentido após validar a lógica de negócio
- **Não recomendado para fase inicial**

---

### 3. Componentes Principais Identificados

```
robo/
├── core/
│   ├── event_bus.py            # Barramento de eventos interno (asyncio)
│   ├── scheduler.py            # Agendamento de polling/candles
│   └── config.py               # Configuração central
├── market_data/
│   ├── feeds/                  # WebSocket + REST por exchange
│   ├── ohlcv_store.py          # Cache em memória + persistência
│   └── candle_aggregator.py    # Agregação de timeframes
├── strategies/
│   ├── base_strategy.py        # Interface comum
│   ├── strategy_registry.py    # Registro dinâmico de estratégias
│   └── [nome_estrategia]/      # Cada estratégia em seu módulo
├── signals/
│   ├── mss_detector.py         # Detecção de Market Structure Shift no 5min
│   ├── fibonacci.py            # Cálculo dos níveis Fib do MSS
│   └── signal_manager.py      # Gerencia sinais ativos aguardando MSS
├── execution/
│   ├── entry_planner.py        # Calcula tamanhos e preços das 3 ordens
│   ├── order_manager.py        # Cria/cancela/monitora ordens
│   ├── position_tracker.py     # Estado de posições abertas
│   └── exit_manager.py         # Parcial, alvo final, breakeven
├── risk/
│   ├── risk_engine.py          # Valida risco antes de qualquer ordem
│   ├── budget_manager.py       # Controle do budget e exposição total
│   └── sizing.py               # Cálculo do tamanho da mão pelo 1% de risco
├── exchanges/
│   ├── base_adapter.py         # Interface comum CEX/DEX
│   ├── cex/
│   │   ├── bybit_adapter.py
│   │   ├── binance_adapter.py
│   │   └── ...
│   └── dex/
│       ├── uniswap_adapter.py
│       ├── oneinch_adapter.py
│       └── ...
├── persistence/
│   ├── models.py               # SQLAlchemy models
│   ├── ohlcv_repository.py
│   ├── order_repository.py
│   └── position_repository.py
├── notifications/
│   ├── telegram_notifier.py
│   └── webhook_notifier.py
└── dashboard/                  # (futuro) Interface web leve
```

---

### 4. Camada de Dados

| Necessidade | Tecnologia Candidata | Justificativa |
|---|---|---|
| Dados OHLCV históricos e em tempo real | **TimescaleDB** (PostgreSQL + extensão) | SQL familiar, queries de séries temporais otimizadas |
| Estado em tempo real (ordens, posições ativas) | **PostgreSQL** (mesmo servidor) | ACID garantido, sem necessidade de segunda tecnologia |
| Cache de candles recentes / locks | **Redis** | In-memory, pub/sub para event bus distribuído futuro |
| Configurações e segredos | **Vault / .env + python-dotenv** | Simples inicialmente, migrável para HashiCorp Vault |

**Alternativa simplificada (MVP):** SQLite + Redis apenas. Migrar para Postgres/TimescaleDB quando o volume de dados justificar.

---

### 5. Conectividade Exchange

#### CEX (Exchanges Centralizadas)
- **CCXT** (Python) — suporte a 100+ exchanges com interface unificada
- WebSocket nativo para feeds de preço em tempo real (ticker, orderbook, trades)
- REST para criação/cancelamento de ordens e consulta de saldo

#### DEX / Redes de Swap
- **web3.py** — interação com contratos EVM (Ethereum, Arbitrum, Base, etc.)
- **ethers.py** (ou integração via subprocess com ethers.js)
- Integrações prioritárias: Uniswap v3, 1inch (agregador), Jupiter (Solana)
- Considerações: gestão de gas, slippage, MEV protection (flashbots RPC, etc.)

---

### 6. Fluxo de Eventos Interno

```
[Market Data Feed]
    │  Novo candle fechado (5min)
    ▼
[Event Bus] ──→ EventType.CANDLE_CLOSED
    │
    ├──→ [Strategy Engine]     (analisa TF alto, emite SIGNAL se condição)
    │         │
    │         ▼ EventType.SIGNAL_GENERATED
    │         └──→ [Signal Manager]  (registra sinal aguardando MSS)
    │
    └──→ [MSS Detector]        (monitora pares com sinal ativo)
              │ MSS confirmado
              ▼ EventType.MSS_CONFIRMED
              └──→ [Entry Planner]  (calcula Fib levels + tamanhos)
                        │
                        ▼ EventType.ORDERS_PLANNED
                        └──→ [Risk Engine]  (valida 1% budget)
                                  │ Aprovado
                                  ▼ EventType.ORDERS_APPROVED
                                  └──→ [Order Manager]  (envia ordens ao exchange)
                                            │
                                            ▼ (monitora fills)
                                            └──→ [Exit Manager] (parcial, alvo, breakeven)
```

---

### 7. Questões em Aberto para Decisão

1. **MVP Scope**: Iniciar com apenas 1 exchange CEX (ex: Bybit) e expandir, ou já projetar os adapters multi-exchange desde o início?

2. **Banco de dados inicial**: TimescaleDB (mais setup) ou SQLite (mais simples para começar) para o MVP?

3. **Event Bus**: asyncio puro (interno ao processo) ou Redis Streams (permite múltiplos processos/workers)?

4. **DEX na V1 ou V2?**: A integração com DEX/swap é significativamente mais complexa. Incluir no MVP ou definir como fase 2?

5. **Interface de monitoramento**: Terminal (Rich/textual), Telegram bot interativo, ou web dashboard desde o início?

6. **Gestão de posições cross-exchange**: Uma operação pode ter legs em exchanges diferentes (ex: comprar numa DEX e hedge numa CEX)?

7. **Paper trading / Backtesting**: Ambiente de simulação antes de operar real — prioridade alta para validar estratégias?

---

### 8. Riscos e Considerações Críticas

| Risco | Mitigação |
|---|---|
| Latência na detecção de MSS + colocação de ordens | WebSocket para dados, ordens assíncronas, monitorar p99 |
| Falha de conectividade com exchange durante operação aberta | Circuit breaker + posição registrada em DB + alerta imediato |
| Erro no cálculo de tamanho de posição (risco > 1%) | Risk Engine como gatekeeper obrigatório, nunca bypassável |
| Manipulação / wick que ativa stop indevidamente | Stop-loss como ordem no exchange, não gerenciado pelo bot |
| Custos de gas em DEX afetando risco/retorno | Gas estimado incluído no cálculo de R:R antes de aprovar operação |
| Múltiplos sinais simultâneos além da capacidade de capital | Budget Manager com limite de exposição total configurável |

---

## Decisões Tomadas — 2026-02-22

| Questão | Decisão |
|---|---|
| Exchange no MVP | **Apenas Bybit CEX** — foco total na lógica de trading |
| DEX / Swap | **Fase 2** — após MVP CEX validado e operando |
| Banco de dados MVP | **SQLite** — zero setup, migrar para TimescaleDB quando escalar |
| Paper Trading / Backtest | **Sim — prioridade no MVP** — validar estratégias antes de capital real |
| Questões 5, 6, 7 | Pendentes para próxima sessão de discussão |

---

## Próximos Passos

1. ~~Responder as questões em aberto~~ — parcialmente concluído
2. Criar o PRD formal em `docs/organized/RoboRagazzi.prd`
3. Criar plano de ação e execution tracker em `docs/organized/`
4. Definir a primeira estratégia de sinal a ser implementada
5. Definir interface de monitoramento (questão 5 — pendente)

---

*Documento gerado em: 2026-02-22*  
*Atualizado em: 2026-02-22 — decisões de escopo do MVP registradas*
