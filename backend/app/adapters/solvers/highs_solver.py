"""SciPy HiGHS MILP solver adapter implementing domain SolverPort."""

from __future__ import annotations

import time

import numpy as np
from scipy.optimize import Bounds, milp
from scipy.optimize import LinearConstraint as ScipyLinearConstraint
from scipy.sparse import csc_matrix

from app.domain.ports.solver import MilpSolution, MilpSpec


class HighsMilpSolverAdapter:
    """Bounded-time HiGHS MILP solver via scipy.optimize.milp."""

    def solve(self, spec: MilpSpec) -> MilpSolution:
        """Solve MilpSpec with configured time_limit_ms and relative MIP gap."""
        t0 = time.perf_counter()
        c = np.array(spec.objective_coeffs, dtype=np.float64)
        lb = np.array(spec.lower_bounds, dtype=np.float64)
        ub = np.array(spec.upper_bounds, dtype=np.float64)
        integrality = np.array(spec.integrality, dtype=np.int32)
        bounds = Bounds(lb=lb, ub=ub)

        constraints: list[ScipyLinearConstraint] = []
        if spec.constraints:
            rows: list[int] = []
            cols: list[int] = []
            vals: list[float] = []
            c_lb = np.empty(len(spec.constraints), dtype=np.float64)
            c_ub = np.empty(len(spec.constraints), dtype=np.float64)
            for row_idx, con in enumerate(spec.constraints):
                c_lb[row_idx] = con.lower_bound
                c_ub[row_idx] = con.upper_bound
                for col_idx, coeff in zip(con.indices, con.coefficients, strict=True):
                    rows.append(row_idx)
                    cols.append(col_idx)
                    vals.append(coeff)
            mat = csc_matrix((vals, (rows, cols)), shape=(len(spec.constraints), spec.num_vars))
            constraints.append(ScipyLinearConstraint(mat, lb=c_lb, ub=c_ub))

        res = milp(
            c=c,
            integrality=integrality,
            bounds=bounds,
            constraints=constraints,
            options={
                "time_limit": max(0.01, spec.time_limit_ms / 1000.0),
                "mip_rel_gap": spec.relative_mip_gap,
                "presolve": True,
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        has_x = res.x is not None and len(res.x) == spec.num_vars
        x_vals = (
            tuple(float(v) for v in res.x)
            if has_x
            else tuple(0.0 for _ in range(spec.num_vars))
        )
        return MilpSolution(
            feasible=bool(has_x and res.status in (0, 1)),
            optimal=bool(res.status == 0),
            timed_out=bool(res.status == 1),
            solve_time_ms=round(elapsed_ms, 3),
            objective_value=float(res.fun) if has_x and res.fun is not None else None,
            variable_values=x_vals,
            solver_name="scipy-highs",
        )
