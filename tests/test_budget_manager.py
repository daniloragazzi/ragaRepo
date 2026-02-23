"""
Tests for BudgetManager — capital allocation tracking.
"""
from __future__ import annotations

import pytest

from robo.risk.budget_manager import BudgetManager


class TestBudgetManager:

    def test_initial_state(self):
        bm = BudgetManager(budget=1000.0)
        assert bm.total_budget == 1000.0
        assert bm.allocated == 0.0
        assert bm.available == 1000.0
        assert bm.reservation_count == 0

    def test_reserve_success(self):
        bm = BudgetManager(budget=1000.0)
        ok = bm.reserve("t1", 100.0)
        assert ok is True
        assert bm.allocated == 100.0
        assert bm.available == 900.0

    def test_reserve_insufficient(self):
        bm = BudgetManager(budget=100.0)
        ok = bm.reserve("t1", 200.0)
        assert ok is False
        assert bm.allocated == 0.0

    def test_reserve_exact_amount(self):
        bm = BudgetManager(budget=100.0)
        ok = bm.reserve("t1", 100.0)
        assert ok is True
        assert bm.available == 0.0

    def test_duplicate_reserve_raises(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 50.0)
        with pytest.raises(ValueError, match="already has a reservation"):
            bm.reserve("t1", 50.0)

    def test_release(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 200.0)
        freed = bm.release("t1")
        assert freed == 200.0
        assert bm.available == 1000.0

    def test_release_missing_raises(self):
        bm = BudgetManager(budget=1000.0)
        with pytest.raises(KeyError):
            bm.release("nonexistent")

    def test_adjust(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 200.0)
        bm.adjust("t1", 100.0)
        assert bm.allocated == 100.0
        assert bm.available == 900.0

    def test_adjust_to_zero_releases(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 200.0)
        bm.adjust("t1", 0.0)
        assert bm.has_reservation("t1") is False
        assert bm.available == 1000.0

    def test_multiple_reservations(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 100.0)
        bm.reserve("t2", 200.0)
        bm.reserve("t3", 300.0)
        assert bm.allocated == 600.0
        assert bm.reservation_count == 3
        bm.release("t2")
        assert bm.allocated == 400.0

    def test_zero_budget_raises(self):
        with pytest.raises(ValueError, match="Budget must be > 0"):
            BudgetManager(budget=0)

    def test_negative_reserve_raises(self):
        bm = BudgetManager(budget=1000.0)
        with pytest.raises(ValueError, match="must be > 0"):
            bm.reserve("t1", -50.0)

    def test_get_reservation(self):
        bm = BudgetManager(budget=1000.0)
        bm.reserve("t1", 123.45)
        assert bm.get_reservation("t1") == 123.45
        assert bm.get_reservation("missing") == 0.0
