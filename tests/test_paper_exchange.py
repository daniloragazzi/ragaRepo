"""
Tests for PaperExchange — in-memory exchange adapter.
"""
from __future__ import annotations

import pytest

from robo.paper_trading.paper_exchange import PaperExchange


@pytest.fixture
def exchange():
    return PaperExchange(initial_balance_usdt=10000.0)


# ── Connection ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_connect_disconnect(exchange):
    assert exchange.name == "paper"
    assert not exchange.is_connected
    await exchange.connect()
    assert exchange.is_connected
    await exchange.disconnect()
    assert not exchange.is_connected


# ── Balance ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_initial_balance(exchange):
    bal = await exchange.fetch_balance()
    assert bal["USDT"]["free"] == 10000.0
    assert bal["USDT"]["total"] == 10000.0


@pytest.mark.asyncio
async def test_reset_balance(exchange):
    exchange.reset_balance(5000.0)
    bal = await exchange.fetch_balance()
    assert bal["USDT"]["free"] == 5000.0


# ── Limit Orders ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_limit_order(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    assert order["id"].startswith("paper_")
    assert order["status"] == "open"
    assert order["type"] == "limit"
    assert order["amount"] == 0.01
    assert order["price"] == 50000.0


@pytest.mark.asyncio
async def test_limit_order_appears_in_open_orders(exchange):
    await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    open_orders = await exchange.fetch_open_orders()
    assert len(open_orders) == 1


@pytest.mark.asyncio
async def test_fetch_open_orders_filter_by_pair(exchange):
    await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    await exchange.create_limit_order(
        pair="ETH/USDT:USDT", side="buy", amount=0.1, price=3000.0,
    )
    btc = await exchange.fetch_open_orders(pair="BTC/USDT:USDT")
    assert len(btc) == 1
    eth = await exchange.fetch_open_orders(pair="ETH/USDT:USDT")
    assert len(eth) == 1
    all_open = await exchange.fetch_open_orders()
    assert len(all_open) == 2


# ── Stop Orders ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_stop_order(exchange):
    order = await exchange.create_stop_order(
        pair="BTC/USDT:USDT", side="sell", amount=0.01, stop_price=49000.0,
    )
    assert order["type"] == "stop"
    assert order["stopPrice"] == 49000.0
    assert order["status"] == "open"


# ── Cancel ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cancel_order(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    cancelled = await exchange.cancel_order(order["id"], "BTC/USDT:USDT")
    assert cancelled["status"] == "cancelled"
    # Should not appear in open orders
    assert len(await exchange.fetch_open_orders()) == 0


@pytest.mark.asyncio
async def test_cancel_already_cancelled_raises(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    await exchange.cancel_order(order["id"], "BTC/USDT:USDT")
    with pytest.raises(ValueError, match="cannot cancel"):
        await exchange.cancel_order(order["id"], "BTC/USDT:USDT")


@pytest.mark.asyncio
async def test_cancel_unknown_order_raises(exchange):
    with pytest.raises(ValueError, match="Unknown order"):
        await exchange.cancel_order("fake_id", "BTC/USDT:USDT")


# ── Fill ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fill_order_buy(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.1, price=50000.0,
    )
    filled = exchange.fill_order(order["id"], 50000.0)
    assert filled is not None
    assert filled["status"] == "filled"
    assert filled["filled"] == 0.1
    # Balance should decrease
    bal = await exchange.fetch_balance()
    assert bal["USDT"]["free"] < 10000.0


@pytest.mark.asyncio
async def test_fill_order_sell(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="sell", amount=0.1, price=50000.0,
    )
    filled = exchange.fill_order(order["id"], 50000.0)
    assert filled is not None
    # Balance should increase
    bal = await exchange.fetch_balance()
    assert bal["USDT"]["free"] > 10000.0


@pytest.mark.asyncio
async def test_fill_already_filled_returns_none(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.1, price=50000.0,
    )
    exchange.fill_order(order["id"], 50000.0)
    result = exchange.fill_order(order["id"], 50000.0)
    assert result is None


# ── Fetch ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fetch_order(exchange):
    order = await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    fetched = await exchange.fetch_order(order["id"], "BTC/USDT:USDT")
    assert fetched["id"] == order["id"]
    assert fetched["status"] == "open"


@pytest.mark.asyncio
async def test_fetch_unknown_order_raises(exchange):
    with pytest.raises(ValueError, match="Unknown order"):
        await exchange.fetch_order("fake_id", "BTC/USDT:USDT")


# ── get_open_orders (sync) ───────────────────────────────────────

@pytest.mark.asyncio
async def test_sync_get_open_orders(exchange):
    await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="buy", amount=0.01, price=50000.0,
    )
    await exchange.create_limit_order(
        pair="BTC/USDT:USDT", side="sell", amount=0.01, price=55000.0,
    )
    open_orders = exchange.get_open_orders()
    assert len(open_orders) == 2
    # Cancel one
    await exchange.cancel_order(open_orders[0]["id"], "BTC/USDT:USDT")
    assert len(exchange.get_open_orders()) == 1


# ── OHLCV (no-op) ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fetch_ohlcv_returns_empty(exchange):
    result = await exchange.fetch_ohlcv("BTC/USDT:USDT", "1h")
    assert result == []
