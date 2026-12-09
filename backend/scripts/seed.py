"""Explicit CLI seed script for simulated golden fixtures (NEVER run on request path)."""

from __future__ import annotations

import argparse
from uuid import UUID

from app.adapters.config import get_settings
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.postgres.session import (
    create_db_engine,
    get_session_factory,
    init_sqlite_schema,
)
from app.adapters.runtime import SystemClock
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.application.supply_service import SupplyService
from app.domain.governance import ActorContext, Role


def seed_database(fixture_id: str = "operational_multibatch") -> None:
    """Seed database tables with chosen simulated fixture and compute initial plans."""
    cfg = get_settings()
    engine = create_db_engine(cfg.database_url)
    if cfg.database_url.startswith("sqlite"):
        init_sqlite_schema(engine)
    factory = get_session_factory(engine)
    clock = SystemClock()
    with factory() as session:
        repo = SqlAlchemySupplyRepository(session)
        svc = SupplyService(
            repo, clock, HighsMilpSolverAdapter(), cfg.audit_ed25519_private_key_b64
        )
        region = "SHIVPURI" if fixture_id == "operational_multibatch" else "DIST-1"
        admin_ctx = ActorContext(
            id=UUID("00000000-0000-0000-0000-000000000099"),
            username="seed_cli",
            role=Role.REGIONAL_APPROVER,
            facility_id=None,
            region=region,
        )
        out = svc.switch_fixture(admin_ctx, fixture_id)
        print(f"Seeded fixture '{fixture_id}': {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed AushadhiPulse simulated fixture data")
    parser.add_argument(
        "--fixture",
        default="operational_multibatch",
        choices=["problem_statement_xyz", "operational_multibatch"],
    )
    args = parser.parse_args()
    seed_database(args.fixture)


if __name__ == "__main__":
    main()
