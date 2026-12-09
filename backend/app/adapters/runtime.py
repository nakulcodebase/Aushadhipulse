"""Concrete Clock and seeded RNG runtime adapters."""

from __future__ import annotations

from datetime import UTC, date, datetime

import numpy as np


class SystemClock:
    """Production UTC clock adapter."""

    def now(self) -> datetime:
        """Return current UTC datetime."""
        return datetime.now(UTC)

    def today(self) -> date:
        """Return current UTC date."""
        return datetime.now(UTC).date()


class FixedClock:
    """Deterministic clock for golden fixtures and unit tests."""

    def __init__(self, fixed_now: datetime) -> None:
        self._now = fixed_now

    def now(self) -> datetime:
        """Return fixed UTC datetime."""
        return self._now

    def today(self) -> date:
        """Return fixed UTC date."""
        return self._now.date()


class NumpySeededRng:
    """Seeded NumPy Generator implementing domain RngPort."""

    def __init__(self, seed: int = 42) -> None:
        self._rng = np.random.default_rng(seed)

    def normal(self, loc: float, scale: float, size: int | None = None) -> object:
        """Sample Normal variates."""
        return self._rng.normal(loc, scale, size=size)

    def poisson(self, lam: float, size: int | None = None) -> object:
        """Sample Poisson variates."""
        return self._rng.poisson(lam, size=size)

    def gamma(self, shape: float, scale: float, size: int | None = None) -> object:
        """Sample Gamma variates."""
        return self._rng.gamma(shape, scale, size=size)

    def uniform(self, low: float = 0.0, high: float = 1.0, size: int | None = None) -> object:
        """Sample Uniform variates."""
        return self._rng.uniform(low, high, size=size)
