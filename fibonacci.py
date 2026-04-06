"""Fast Fibonacci using the fast doubling method — O(log n) time, O(1) space.

Based on the identities:
    F(2k)   = F(k) * [2*F(k+1) - F(k)]
    F(2k+1) = F(k)^2 + F(k+1)^2
"""


def fibonacci(n: int) -> int:
    """Return the n-th Fibonacci number (0-indexed). Handles negative indices."""
    if n < 0:
        # F(-n) = (-1)^(n+1) * F(n)
        result = fibonacci(-n)
        return result if (-n) % 2 == 1 else -result
    return _fast_doubling(n)[0]


def _fast_doubling(n: int) -> tuple[int, int]:
    """Return (F(n), F(n+1)) using fast doubling."""
    if n == 0:
        return (0, 1)
    a, b = _fast_doubling(n >> 1)
    c = a * (2 * b - a)
    d = a * a + b * b
    if n & 1:
        return (d, c + d)
    return (c, d)


if __name__ == "__main__":
    import sys

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    for i in range(n + 1):
        print(f"F({i}) = {fibonacci(i)}")
