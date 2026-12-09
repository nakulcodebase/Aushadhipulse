"""Injected Clock port so pure domain code never calls datetime.now() or date.today()."""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol


class Clock(Protocol):
    """Abstract clock interface."""

    def now(self) -> datetime:
        """Return current timezone-aware UTC datetime."""
        ...

    def today(self) -> date:
        """Return current UTC calendar date."""
        ...
