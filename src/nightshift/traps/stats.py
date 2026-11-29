"""One-sided confidence bounds for a failure rate, so that 'no failures in N runs' is never reported as '0%'.

`upper_bound(0, N)` is the closed form 1 - alpha^(1/N) quoted in CLAUDE.md section 12a (0 failures in 10 runs still
allows a true failure rate of up to about 26%). For one or more failures it is the exact Clopper-Pearson one-sided upper
limit, found by bisection.
"""

from __future__ import annotations

from math import comb


def _cdf(failures: int, n: int, p: float) -> float:
    """P(X <= failures) for X ~ Binomial(n, p)."""
    return sum(comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(failures + 1))


def upper_bound(failures: int, n: int, confidence: float = 0.95) -> float:
    """The largest true failure rate that the data still allows at this one-sided confidence."""
    if n <= 0:
        raise ValueError("n must be positive")
    if not 0 <= failures <= n:
        raise ValueError("failures must be between 0 and n")
    if failures == n:
        return 1.0
    alpha = 1 - confidence
    if failures == 0:
        return 1 - alpha ** (1 / n)
    low, high = failures / n, 1.0
    for _ in range(80):
        mid = (low + high) / 2
        if _cdf(failures, n, mid) > alpha:
            low = mid
        else:
            high = mid
    return (low + high) / 2
