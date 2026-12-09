"""Initial schema with PostgreSQL RLS, audit immutability, and keyset indexes.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.adapters.postgres.models import Base

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        # Row-Level Security (RLS) compatible with PgBouncer transaction pooling via SET LOCAL
        for tbl in ("inventory_ledger", "stock_positions", "inventory_batches", "procurement_proposals"):
            op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
            op.execute(
                f"""
                CREATE POLICY {tbl}_facility_isolation ON {tbl}
                USING (
                    COALESCE(NULLIF(current_setting('app.is_regional', true), '')::boolean, false)
                    OR facility_id = NULLIF(current_setting('app.current_facility_id', true), '')::uuid
                );
                """
            )
        op.execute("ALTER TABLE transfer_proposals ENABLE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY transfer_proposals_isolation ON transfer_proposals
            USING (
                COALESCE(NULLIF(current_setting('app.is_regional', true), '')::boolean, false)
                OR from_facility_id = NULLIF(current_setting('app.current_facility_id', true), '')::uuid
                OR to_facility_id = NULLIF(current_setting('app.current_facility_id', true), '')::uuid
            );
            """
        )

        # Immutable audit_logs & inventory_ledger
        op.execute("REVOKE UPDATE, DELETE ON audit_logs FROM PUBLIC;")
        op.execute(
            """
            CREATE OR REPLACE FUNCTION aushadhi_prevent_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'Table % is append-only; UPDATE/DELETE forbidden', TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        for tbl in ("audit_logs", "inventory_ledger"):
            op.execute(
                f"""
                CREATE TRIGGER trg_{tbl}_immutable
                BEFORE UPDATE OR DELETE ON {tbl}
                FOR EACH ROW EXECUTE FUNCTION aushadhi_prevent_mutation();
                """
            )
    elif bind.dialect.name == "sqlite":
        for tbl in ("audit_logs", "inventory_ledger"):
            op.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS trg_{tbl}_no_update
                BEFORE UPDATE ON {tbl}
                BEGIN
                    SELECT RAISE(ABORT, '{tbl} is append-only');
                END;
                """
            )
            op.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS trg_{tbl}_no_delete
                BEFORE DELETE ON {tbl}
                BEGIN
                    SELECT RAISE(ABORT, '{tbl} is append-only');
                END;
                """
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS aushadhi_prevent_mutation CASCADE;")
    Base.metadata.drop_all(bind=bind)
