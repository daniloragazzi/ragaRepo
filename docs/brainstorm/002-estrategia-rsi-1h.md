# Brainstorm 002 — Primeira Estratégia de Sinal: RSI 1H

**Data:** 2026-02-22  
**Status:** Decisão tomada  
**Referência:** [../organized/RoboRagazzi.prd](../organized/RoboRagazzi.prd)

---

## Decisão

**Primeira estratégia:** RSI sobrecomprado / sobrevendido no gráfico de **1H**

Motivação: simples, bem documentada, fácil de validar, e semanticamente coerente com a lógica de entrada — buscamos exaustão de movimento no TF alto para então aguardar o MSS no 5min como confirmação de reversão.

---

## Lógica da Estratégia

```
RSI(14) no 1H
    ├─ RSI fecha > 70 → SINAL SHORT (mercado sobrecomprado, aguardar MSS de reversão baixista)
    └─ RSI fecha < 30 → SINAL LONG  (mercado sobrevendido, aguardar MSS de reversão altista)
```

### Condições de Geração de Sinal

| Condição | Ação | Direção |
|---|---|---|
| RSI(14) fecha **acima de 70** (entra na zona sobrecomprada) | Emite sinal | SHORT |
| RSI(14) fecha **abaixo de 30** (entra na zona sobrevendida) | Emite sinal | LONG |

> **Nota:** O sinal é gerado no **primeiro candle 1H que fecha dentro da zona extrema**. O RSI pode permanecer na zona por múltiplos candles — apenas o primeiro crossing dispara o sinal. O que define a entrada real (preço, direção confirmada, timing) é o **MSS no 5min**, não o retorno do RSI à zona neutra.

### Condições de Invalidação do Sinal

| Condição | Ação |
|---|---|
| RSI retorna à zona neutra (< 70 para short, > 30 para long) E o preço rompe o nível de invalidação | Cancela sinal |
| Preço rompe o nível de invalidação configurado (ex: máxima/mínima dos últimos N candles 1H) | Cancela sinal |
| Timeout: MSS não confirmado dentro de X candles de 5min após o sinal | Cancela sinal (configurável, sugestão: 48 candles × 5min = 4 horas) |

---

## Parâmetros Configuráveis

| Parâmetro | Valor padrão | Descrição |
|---|---|---|
| `rsi_period` | 14 | Período do RSI |
| `overbought_level` | 70 | Nível de sobrecompra |
| `oversold_level` | 30 | Nível de sobrevenda |
| `signal_on_exit` | True | Sinal na saída da zona (vs entrada) |
| `mss_timeout_candles_5m` | 48 | Candles de 5min para timeout do sinal (4h) |
| `timeframe` | 1H | Timeframe de análise |
| `pairs` | configurável | Lista de pares a monitorar |

---

## Fluxo Completo com MSS

```
[Candle 1H fecha]
    │
    ▼
[RSIStrategy.evaluate()]
    │  RSI(14) sai da zona extrema?
    ├─ NÃO → aguarda próximo candle
    └─ SIM → emite Signal(pair, direction, rsi_value, invalidation_level)
                  │
                  ▼
         [SignalManager registra sinal ativo]
                  │
                  ▼
         [MSSDetector monitora par no 5min]
                  │
                  ├─ MSS confirmado → EntryPlanner → Risk → Ordens
                  ├─ Sinal invalidado → descarta
                  └─ Timeout → descarta
```

---

## Considerações e Cuidados

1. **Divergência RSI**: Em versão futura, adicionar detecção de divergência (preço faz nova máxima mas RSI não) como filtro adicional de qualidade de sinal.

2. **Timeframe maior como filtro**: Em versão futura, usar RSI do 4H como filtro de tendência — só pegar longs no 1H se o 4H também estiver em sobrevenda ou tendência de alta.

3. **Múltiplos sinais simultâneos**: Se RSI de 3 pares diferentes sinalizarem ao mesmo tempo, o BudgetManager controla a exposição total. Não há restrição a nível de estratégia.

4. **RSI em mercado lateral**: O RSI oscila frequentemente entre 30 e 70 em ranging markets, gerando falsos sinais. O MSS como filtro de confirmação já mitiga grande parte disso.

---

## Próximos Passos

- Criar spec técnica em `docs/organized/tech-spec-rsi-strategy.md`
- Atualizar execution tracker (Q-01 resolvido)
- Iniciar codificação a partir da Sprint 1

---

*Documento gerado em: 2026-02-22*
