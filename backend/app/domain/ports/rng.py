"""Injected seeded RNG port so pure domain code never imports random directly."""

from __future__ import annotations

from typing import Any, Protocol


class RngPort(Protocol):
    """Abstract seeded random number generator interface."""

    def normal(self, loc: float, scale: float, size: int | None = None) -> Any:
        """Sample from a Normal distribution."""
        ...

    def poisson(self, lam: float, size: int | None = None) -> Any:
        """Sample from a Poisson distribution."""
        ...

    def gamma(self, shape: float, scale: float, size: int | None = None) -> Any:
        """Sample from a Gamma distribution."""
        ...

    def uniform(self, low: float = 0.0, high: float = 1.0, size: int | None = None) -> Any:
        """Sample from a Uniform distribution."""
        ...
