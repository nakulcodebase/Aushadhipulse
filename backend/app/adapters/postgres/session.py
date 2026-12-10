"""SQLAlchemy engine/session factory with transaction-scoped PostgreSQL RLS support."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.postgres.models import Base

_UNSUPPORTED_LIBPQ_PARAMS = frozenset(
    {"supa", "pgbouncer", "connection_limit", "pool_timeout", "schema"}
)


class _CursorConnection(Protocol):
    def cursor(self) -> Any: ...


def normalize_database_url(database_url: str) -> str:
    """Normalize postgres URLs for psycopg v3 and strip provider-only query options."""
    url = database_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]

    if url.startswith("sqlite"):
        return url

    parts = urlsplit(url)
    if not parts.query:
        return url
    filtered = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _UNSUPPORTED_LIBPQ_PARAMS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment))


def create_db_engine(database_url: str) -> Engine:
    """Create SQLAlchemy engine tuned for pooled PostgreSQL or test SQLite."""
    normalized_url = normalize_database_url(database_url)
    is_sqlite = normalized_url.startswith("sqlite")
    kwargs: dict[str, object] = {"future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = 2
        kwargs["max_overflow"] = 3
        if normalized_url.startswith("postgresql+psycopg://"):
            # Disable server-side prepared statements for PgBouncer / Neon transaction pooling
            kwargs["connect_args"] = {"prepare_threshold": None}

    engine = create_engine(normalized_url, **kwargs)
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn: _CursorConnection, _conn_record: object) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def install_sqlite_append_only_triggers(engine: Engine) -> None:
    """Install SQLite unit-test triggers enforcing immutability on audit_logs & inventory_ledger."""
    if not engine.url.drivername.startswith("sqlite"):
        return
    with engine.begin() as conn:
        for table in ("audit_logs", "inventory_ledger"):
            conn.execute(
                text(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS trg_{table}_no_update
                    BEFORE UPDATE ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, '{table} is append-only');
                    END;
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS trg_{table}_no_delete
                    BEFORE DELETE ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, '{table} is append-only');
                    END;
                    """
                )
            )


def init_sqlite_schema(engine: Engine) -> None:
    """Create schema and append-only triggers strictly for isolated SQLite tests/dev."""
    Base.metadata.create_all(bind=engine)
    install_sqlite_append_only_triggers(engine)


def set_rls_session_context(
    session: Session,
    *,
    facility_id: UUID | None,
    is_regional: bool,
) -> None:
    """Bind transaction-local PostgreSQL RLS GUCs compatible with PgBouncer transaction pooling."""
    if session.bind is None or session.bind.dialect.name != "postgresql":
        return
    fac_str = str(facility_id) if facility_id is not None else ""
    reg_str = "true" if is_regional else "false"
    session.execute(
        text("SELECT set_config('app.current_facility_id', :fid, true)"), {"fid": fac_str}
    )
    session.execute(text("SELECT set_config('app.is_regional', :reg, true)"), {"reg": reg_str})


def acquire_audit_lock(session: Session) -> None:
    """Acquire transaction-scoped advisory lock on PostgreSQL for audit sequence numbers."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(72839104)"))


def get_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return configured SQLAlchemy sessionmaker."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def session_scope(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield session and guarantee rollback on error."""
    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
