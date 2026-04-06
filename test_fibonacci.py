"""Tests for fast Fibonacci implementation."""
import pytest
from fibonacci import fibonacci


@pytest.mark.parametrize("n, expected", [
    (0, 0), (1, 1), (2, 1), (3, 2), (4, 3), (5, 5),
    (6, 8), (7, 13), (10, 55), (20, 6765), (50, 12586269025),
])
def test_known_values(n, expected):
    assert fibonacci(n) == expected


def test_negative_indices():
    # F(-1)=1, F(-2)=-1, F(-3)=2, F(-4)=-3, F(-5)=5
    assert fibonacci(-1) == 1
    assert fibonacci(-2) == -1
    assert fibonacci(-3) == 2
    assert fibonacci(-4) == -3
    assert fibonacci(-5) == 5


def test_large_value():
    """F(100) should compute instantly with O(log n)."""
    assert fibonacci(100) == 354224848179261915075


def test_very_large():
    """F(1000) — verifies no stack overflow or slowdown."""
    result = fibonacci(1000)
    assert result > 0
    assert len(str(result)) == 209  # F(1000) has 209 digits
