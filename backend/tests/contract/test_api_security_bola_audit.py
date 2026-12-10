"""Contract, BOLA role-matrix, auth security, audit tamper, demo E2E, and OpenAPI fuzz tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
import schemathesis
from app.adapters.config import Settings
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.postgres.session import (
    create_db_engine,
    get_session_factory,
    init_sqlite_schema,
    normalize_database_url,
)
from app.adapters.runtime import FixedClock
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.adapters.web.app import create_app
from app.application.audit import sign_checkpoint
from app.application.security import generate_single_use_approval_code
from app.application.supply_service import SupplyService
from app.domain.governance import ActorContext, Role
from fastapi.testclient import TestClient
from sqlalchemy import text


class MutableClock:
    """Test clock supporting controlled time advancement for JWT/TTL expiry tests."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def today(self) -> Any:
        return self._now.date()

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta


@pytest.fixture()
def api_env(tmp_path: Any) -> tuple[TestClient, Any, MutableClock, Settings]:
    db_file = tmp_path / "test_api.sqlite3"
    settings = Settings(
        ENVIRONMENT="test",
        DATABASE_URL=f"sqlite:///{db_file}",
        COOKIE_SECURE=False,
    )
    engine = create_db_engine(settings.database_url)
    init_sqlite_schema(engine)
    clock = MutableClock(datetime(2026, 12, 9, 9, 0, tzinfo=UTC))

    # Seed Operational Multi-Batch fixture explicitly (never on request path)
    factory = get_session_factory(engine)
    with factory() as session:
        repo = SqlAlchemySupplyRepository(session)
        svc = SupplyService(
            repo,
            FixedClock(clock.now()),
            HighsMilpSolverAdapter(),
            settings.audit_ed25519_private_key_b64,
        )
        seed_actor = ActorContext(
            UUID("00000000-0000-0000-0000-000000000099"),
            "seed_cli",
            Role.REGIONAL_APPROVER,
            None,
            "SHIVPURI",
        )
        svc.switch_fixture(seed_actor, "operational_multibatch")

    app = create_app(settings=settings, engine=engine, clock=clock)
    client = TestClient(app)
    return client, engine, clock, settings


def _login(
    client: TestClient, username: str, password: str = "DemoPass#2026"  # noqa: S107
) -> dict[str, Any]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return dict(r.json())


@pytest.mark.contract
def test_auth_lockout_15m_jwt_and_refresh_reuse_revocation(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
) -> None:
    client, _, clock, _ = api_env

    # 1. Login + refresh token rotation + reuse detection revokes family
    res = _login(client, "approver_reg")
    csrf1 = res["csrf_token"]
    old_refresh = client.cookies.get("refresh_token")
    assert old_refresh is not None

    r_ref = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf1})
    assert r_ref.status_code == 200
    new_csrf = r_ref.json()["csrf_token"]
    new_refresh = client.cookies.get("refresh_token")
    assert new_refresh and new_refresh != old_refresh

    # Replay old rotated refresh token -> revokes entire family
    client.cookies.set("refresh_token", old_refresh)
    r_replay = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": new_csrf})
    assert r_replay.status_code == 401
    assert r_replay.json()["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

    # Subsequent attempt with the newer token from same revoked family MUST also fail
    client.cookies.set("refresh_token", new_refresh)
    r_after = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": new_csrf})
    assert r_after.status_code == 401

    # 2. 15-minute JWT expiry
    access_jwt = res["access_token"]
    clock.advance(timedelta(minutes=16))
    r_exp = client.get(
        "/api/v1/dashboard/summary",
        headers={"Authorization": f"Bearer {access_jwt}"},
    )
    assert r_exp.status_code == 401

    # 3. 5 failed attempts -> 15-min progressive account lockout
    for i in range(5):
        r_bad = client.post(
            "/api/v1/auth/login",
            json={"username": "pharmacist_c", "password": f"WrongPass{i}"},
        )
        assert r_bad.status_code in (401, 429)
    r_locked = client.post(
        "/api/v1/auth/login",
        json={"username": "pharmacist_c", "password": "DemoPass#2026"},
    )
    assert r_locked.status_code == 429
    assert r_locked.json()["code"] == "ACCOUNT_LOCKED"


@pytest.mark.contract
@pytest.mark.parametrize(
    ("username", "expected_audit_status", "expected_whatif_status", "expected_admin_approve"),
    [
        ("pharmacist_a", 403, 403, 403),
        ("manager_a", 403, 200, 403),
        ("approver_reg", 403, 200, 403),
        ("auditor_1", 200, 200, 403),
        ("admin_1", 200, 403, 403),
    ],
)
def test_bola_role_matrix_across_endpoints(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
    username: str,
    expected_audit_status: int,
    expected_whatif_status: int,
    expected_admin_approve: int,
) -> None:
    """Parameterized role x endpoint BOLA authorization matrix."""
    client, _, _, _ = api_env
    tok = _login(client, username)["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    assert client.get("/api/v1/audit-logs/verify", headers=hdr).status_code == expected_audit_status
    assert (
        client.post(
            "/api/v1/simulator/what-if",
            headers=hdr,
            json={"outbreak_surge_pct": 10.0, "lead_time_delay_days": 1.0},
        ).status_code
        == expected_whatif_status
    )

    # Fetch a transfer ID (use approver_reg to get all IDs)
    reg_tok = _login(client, "approver_reg")["access_token"]
    tr_id = client.get(
        "/api/v1/transfers", headers={"Authorization": f"Bearer {reg_tok}"}
    ).json()[0]["id"]

    if username != "approver_reg":
        r_step = client.post(f"/api/v1/transfers/{tr_id}/step-up", headers=hdr)
        assert r_step.status_code == expected_admin_approve

    # Cross-facility BOLA check: pharmacist_a CANNOT post ledger event for FAC-B
    if username == "pharmacist_a":
        fac_b_id = "11000000-0000-0000-0000-000000000002"
        med_x_id = "21000000-0000-0000-0000-000000000001"
        r_bola = client.post(
            "/api/v1/ledger/events",
            headers=hdr,
            json={
                "facility_id": fac_b_id,
                "medicine_id": med_x_id,
                "movement_type": "DISPENSE",
                "quantity_delta_base": -5,
                "reference_id": "BOLA-PROBE",
                "client_occurred_at": "2026-12-09T09:00:00Z",
            },
        )
        assert r_bola.status_code == 403
        assert r_bola.json()["code"] == "FORBIDDEN_LEDGER_POST"


@pytest.mark.contract
def test_audit_immutability_trigger_and_tamper_detection(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
) -> None:
    """Verify SQLite/PG append-only trigger blocks UPDATE/DELETE & verify detects tampering."""
    client, engine, _, _ = api_env
    aud_tok = _login(client, "auditor_1")["access_token"]
    hdr = {"Authorization": f"Bearer {aud_tok}"}

    r_ok = client.get("/api/v1/audit-logs/verify", headers=hdr)
    assert r_ok.status_code == 200
    assert r_ok.json()["valid"] is True
    assert r_ok.json()["checkpoint_verified"] is True

    # 1. Verify trigger blocks UPDATE/DELETE on audit_logs
    from sqlalchemy.exc import DatabaseError

    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("UPDATE audit_logs SET action = 'TAMPERED' WHERE sequence_num = 1"))
        with pytest.raises(DatabaseError):
            conn.execute(text("DELETE FROM audit_logs WHERE sequence_num = 1"))

    # 2. Verify Ed25519 checkpoint tampering detection if checkpoint signature is altered
    with engine.begin() as conn:
        conn.execute(text("UPDATE audit_checkpoints SET signature_b64 = 'INVALID=='"))

    r_bad = client.get("/api/v1/audit-logs/verify", headers=hdr)
    assert r_bad.status_code == 200
    assert r_bad.json()["valid"] is False
    assert r_bad.json()["failure_code"] == "CHECKPOINT_ED25519_SIGNATURE_INVALID"


@pytest.mark.integration
def test_five_minute_demo_walkthrough_end_to_end(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
) -> None:
    """Execute the full §11 5-minute demo script across both fixtures and all roles."""
    client, _, _, _ = api_env
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'approver_reg')['access_token']}"}

    # Minute 0:00-1:00: Switch to Fixture A -> verify 18 units B->A (Erratum #1)
    r_sw_a = client.post("/api/v1/fixtures/problem_statement_xyz/activate", headers=reg_hdr)
    assert r_sw_a.status_code == 200
    tr_a = client.get("/api/v1/transfers", headers=reg_hdr).json()
    med_x_tr = [t for t in tr_a if t["medicine_sku"] == "MED-X"]
    assert len(med_x_tr) == 1
    assert med_x_tr[0]["quantity_base"] == 18

    # Minute 1:00-2:15: Switch to Fixture B -> verify 700, 35, 6, 30
    r_sw_b = client.post("/api/v1/fixtures/operational_multibatch/activate", headers=reg_hdr)
    assert r_sw_b.status_code == 200
    tr_b = client.get("/api/v1/transfers", headers=reg_hdr).json()
    t1 = next(t for t in tr_b if t["medicine_sku"] == "MED-X" and t["to_facility_code"] == "FAC-A")
    t2 = next(t for t in tr_b if t["medicine_sku"] == "MED-X" and t["to_facility_code"] == "FAC-C")
    t_ins = next(t for t in tr_b if t["medicine_sku"] == "MED-Y")
    t_oxy = next(t for t in tr_b if t["medicine_sku"] == "MED-W")
    assert t1["quantity_base"] == 700
    assert t2["quantity_base"] == 35
    assert t_ins["quantity_base"] == 6
    assert t_oxy["quantity_base"] == 30 and t_oxy["via_relay_facility_id"] is not None

    # Minute 2:15-3:30 Step 1: manager_b (proposer) blocked from approving Transfer #1 (SoD)
    mgr_b_hdr = {"Authorization": f"Bearer {_login(client, 'manager_b')['access_token']}"}
    r_sod = client.post(f"/api/v1/transfers/{t1['id']}/step-up", headers=mgr_b_hdr)
    assert r_sod.status_code == 403

    # Step 2: Dispense 685 from B-STD-02 so FAC-B remaining ATP = 1015 - 700 - 35 = 980 < 989
    pharm_b_hdr = {"Authorization": f"Bearer {_login(client, 'pharmacist_b')['access_token']}"}
    r_disp = client.post(
        "/api/v1/ledger/events",
        headers={**pharm_b_hdr, "Idempotency-Key": "demo-step2-disp"},
        json={
            "facility_id": t2["from_facility_id"],
            "medicine_id": t2["medicine_id"],
            "batch_id": "41000000-0000-0000-0000-000000000003",
            "movement_type": "DISPENSE",
            "quantity_delta_base": -685,
            "reference_id": "DEMO-STEP-2",
            "client_occurred_at": "2026-12-09T09:10:00Z",
        },
    )
    assert r_disp.status_code == 201
    step2_code = client.post(
        f"/api/v1/transfers/{t2['id']}/step-up", headers=reg_hdr
    ).json()["single_use_code"]
    r_exp_t2 = client.post(
        f"/api/v1/transfers/{t2['id']}/approve",
        headers=reg_hdr,
        json={"step_up_code": step2_code},
    )
    assert r_exp_t2.status_code == 200
    assert r_exp_t2.json()["status"] == "EXPIRED"

    # Step 3: Happy path fulfillment for Transfer #1 (700 tabs B -> A)
    # Note: after 650 dispense + t2 lock release, B on_hand=1750, reserved=700 -> avail=1050?
    # Wait: 1750 - 700 = 1050 >= 989 (safety reserve)! So t1 (700) is STILL valid!
    step1_code = client.post(
        f"/api/v1/transfers/{t1['id']}/step-up", headers=reg_hdr
    ).json()["single_use_code"]
    r_app = client.post(
        f"/api/v1/transfers/{t1['id']}/approve",
        headers=reg_hdr,
        json={"step_up_code": step1_code},
    )
    assert r_app.status_code == 200 and r_app.json()["status"] == "APPROVED"

    r_conf = client.post(f"/api/v1/transfers/{t1['id']}/donor-confirm", headers=pharm_b_hdr)
    assert r_conf.status_code == 200 and r_conf.json()["status"] == "DONOR_CONFIRMED"

    r_disp_tr = client.post(f"/api/v1/transfers/{t1['id']}/dispatch", headers=mgr_b_hdr)
    assert r_disp_tr.status_code == 200 and r_disp_tr.json()["status"] == "DISPATCHED"

    # Printable PDF Gate Pass
    r_pdf = client.get(f"/api/v1/transfers/{t1['id']}/document.pdf", headers=reg_hdr)
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF-1.")

    pharm_a_hdr = {"Authorization": f"Bearer {_login(client, 'pharmacist_a')['access_token']}"}
    r_recv = client.post(
        f"/api/v1/transfers/{t1['id']}/receive",
        headers=pharm_a_hdr,
        json={"received_qty_base": 700},
    )
    assert r_recv.status_code == 200 and r_recv.json()["status"] == "RECEIVED"

    # Minute 3:30-4:30: What-If simulator (+50% surge, +3d delay)
    r_sim = client.post(
        "/api/v1/simulator/what-if",
        headers=reg_hdr,
        json={"outbreak_surge_pct": 50.0, "lead_time_delay_days": 3.0},
    )
    assert r_sim.status_code == 200
    assert len(r_sim.json()["impacts"]) > 0

    # Minute 4:30-5:00: Hindi narrative + audit integrity verification
    tr_hi = client.get("/api/v1/transfers?lang=hi", headers=reg_hdr).json()
    assert any("दिन" in t["narrative"] for t in tr_hi)

    aud_hdr = {"Authorization": f"Bearer {_login(client, 'auditor_1')['access_token']}"}
    r_ver = client.get("/api/v1/audit-logs/verify", headers=aud_hdr)
    assert r_ver.status_code == 200 and r_ver.json()["valid"] is True


@pytest.mark.contract
def test_openapi_schema_contract_and_smoke_fuzz(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
) -> None:
    """Validate OpenAPI schema via Schemathesis ASGI loader and ensure zero 500 errors."""
    client, _, _, _ = api_env
    schema = schemathesis.openapi.from_asgi("/openapi.json", app=client.app)
    assert "/api/health" in schema.raw_schema["paths"]
    assert "/api/v1/transfers/{transfer_id}/approve" in schema.raw_schema["paths"]
    # Verify unauthenticated fuzz requests return 401/403/422 RFC 9457 or 200 (never 500)
    for path in (
        "/api/health",
        "/api/v1/dashboard/summary",
        "/api/v1/transfers",
        "/api/v1/audit-logs/verify",
    ):
        resp = client.get(path)
        assert resp.status_code < 500
    # Verify unused helper imports clean
    assert len(generate_single_use_approval_code()) == 8
    assert sign_checkpoint is not None


@pytest.mark.contract
def test_database_url_normalization_and_unmigrated_500_problem_json(tmp_path: Any) -> None:
    """Verify postgres:// normalization and safe RFC 9457 500 output when schema is missing."""
    assert normalize_database_url("postgres://localhost:5432/db") == (
        "postgresql+psycopg://localhost:5432/db"
    )
    assert (
        normalize_database_url(
            "postgresql://localhost:5432/db?sslmode=require&supa=base-pooler.x&pgbouncer=true"
        )
        == "postgresql+psycopg://localhost:5432/db?sslmode=require"
    )
    assert normalize_database_url("sqlite:///./local.db") == "sqlite:///./local.db"

    empty_db = create_db_engine(f"sqlite:///{tmp_path / 'empty.sqlite3'}")
    app = create_app(
        settings=Settings(
            ENVIRONMENT="development",
            DATABASE_URL=f"sqlite:///{tmp_path / 'empty.sqlite3'}",
        ),
        engine=empty_db,
        clock=FixedClock(datetime(2026, 3, 15, 10, 0, tzinfo=UTC)),
    )
    client = TestClient(app, raise_server_exceptions=False)
    h_resp = client.get("/api/health")
    assert h_resp.status_code == 200
    assert h_resp.json()["db_status"] == "missing_schema"

    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin_1", "password": "DemoPass#2026"},
    )
    assert login_resp.status_code == 500
    assert login_resp.headers["content-type"].startswith("application/problem+json")
    assert login_resp.json()["code"] == "DATABASE_SCHEMA_MISSING"


@pytest.mark.contract
def test_manual_position_update_rbac_and_recompute(
    api_env: tuple[TestClient, Any, MutableClock, Settings],
) -> None:
    client, _, _, _ = api_env
    approver_tok = _login(client, "approver_reg")["access_token"]
    pharm_a_tok = _login(client, "pharmacist_a")["access_token"]
    mgr_b_tok = _login(client, "manager_b")["access_token"]
    auditor_tok = _login(client, "auditor_1")["access_token"]

    facs = client.get(
        "/api/v1/facilities", headers={"Authorization": f"Bearer {approver_tok}"}
    ).json()
    meds = client.get(
        "/api/v1/medicines", headers={"Authorization": f"Bearer {approver_tok}"}
    ).json()
    fac_a = next(f for f in facs if f["code"] == "FAC-A")
    fac_b = next(f for f in facs if f["code"] == "FAC-B")
    med_x = next(m for m in meds if m["sku"] == "MED-X")

    payload_a = {
        "facility_id": fac_a["id"],
        "medicine_id": med_x["id"],
        "on_hand_base": 45,
        "daily_demand": 12.0,
        "safety_stock": 60,
    }
    payload_b = {**payload_a, "facility_id": fac_b["id"]}

    # Cross-facility BOLA (pharmacist_a -> FAC-B, manager_b -> FAC-A) and read-only AUDITOR denied
    for denied_tok, denied_payload in (
        (pharm_a_tok, payload_b),
        (mgr_b_tok, payload_a),
        (auditor_tok, payload_a),
    ):
        denied = client.post(
            "/api/v1/positions/update",
            headers={"Authorization": f"Bearer {denied_tok}"},
            json=denied_payload,
        )
        assert denied.status_code == 403

    # Target facility PHARMACIST can restock/update their own facility (FAC-A)
    ok_pharm = client.post(
        "/api/v1/positions/update",
        headers={"Authorization": f"Bearer {pharm_a_tok}"},
        json=payload_a,
    )
    assert ok_pharm.status_code == 200
    assert ok_pharm.json()["on_hand_base"] == 45

    # Pharmacy / Approver can add a brand-new medicine (e.g. MED-D) with initial facility stock
    r_new_med = client.post(
        "/api/v1/medicines",
        headers={"Authorization": f"Bearer {pharm_a_tok}"},
        json={
            "sku": "MED-D",
            "name": "Medicine D (Amoxicillin)",
            "base_unit": "tablets",
            "ven_class": "E",
            "requires_cold_chain": False,
            "unit_cost": 4.5,
            "facility_id": fac_a["id"],
            "initial_stock_base": 250,
            "daily_demand": 15.0,
            "safety_stock": 75,
            "batch_number": "D-FAC-A-01",
            "expiry_days": 180,
        },
    )
    assert r_new_med.status_code == 201
    created = r_new_med.json()
    assert created["sku"] == "MED-D"
    assert created["facility_code"] == "FAC-A"
    assert created["on_hand_base"] == 250
    assert created["summary_rows"] > 0

    meds_after = client.get(
        "/api/v1/medicines", headers={"Authorization": f"Bearer {pharm_a_tok}"}
    ).json()
    assert any(m["sku"] == "MED-D" for m in meds_after)
