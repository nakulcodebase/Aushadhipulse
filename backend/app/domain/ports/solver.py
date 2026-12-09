"""MILP solver port decoupling domain optimization from concrete solver libraries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LinearConstraint:
    """Linear inequality or equality constraint: lower <= sum(coeffs[i] * x[i]) <= upper."""

    indices: tuple[int, ...]
    coefficients: tuple[float, ...]
    lower_bound: float
    upper_bound: float


@dataclass(frozen=True)
class MilpSpec:
    """Pure MILP problem specification constructed by the domain optimizer."""

    num_vars: int
    objective_coeffs: tuple[float, ...]
    lower_bounds: tuple[float, ...]
    upper_bounds: tuple[float, ...]
    integrality: tuple[int, ...]  # 0 = continuous, 1 = integer/binary
    constraints: tuple[LinearConstraint, ...]
    time_limit_ms: int = 300
    relative_mip_gap: float = 0.01


@dataclass(frozen=True)
class MilpSolution:
    """Solution returned by a SolverPort implementation."""

    feasible: bool
    optimal: bool
    timed_out: bool
    solve_time_ms: float
    objective_value: float | None
    variable_values: tuple[float, ...]
    solver_name: str


class SolverPort(Protocol):
    """Abstract MILP solver interface."""

    def solve(self, spec: MilpSpec) -> MilpSolution:
        """Solve the given MILP specification within its time limit."""
        ...
