export interface AuthUser {
  id: string;
  username: string;
  role: "PHARMACIST" | "FACILITY_MANAGER" | "REGIONAL_APPROVER" | "AUDITOR" | "ADMIN";
  facility_id: string | null;
  region: string;
}

export interface RiskSummaryItem {
  fixture_id: string;
  facility_id: string;
  medicine_id: string;
  facility_code: string;
  facility_name: string;
  medicine_sku: string;
  medicine_name: string;
  ven_class: string;
  on_hand_base: number;
  daily_demand_p50: number;
  dos_p10: number;
  dos_p50: number;
  dos_p90: number;
  stockout_probability: number;
  risk_level: "CRITICAL" | "WARNING" | "HEALTHY";
  risk_score: number;
  projected_wastage_units: number;
  projected_wastage_inr: number;
  confidence: number;
  outbound_frozen: boolean;
}

export interface DashboardSummary {
  fixture_id: string;
  kpis: {
    critical_series_count: number;
    projected_wastage_inr: number;
    pending_transfers_count: number;
    procurement_savings_inr: number;
  };
  items: RiskSummaryItem[];
  next_cursor: { score: number; facility_id: string; medicine_id: string } | null;
}

export interface TransferItem {
  id: string;
  fixture_id: string;
  medicine_id: string;
  medicine_sku: string;
  medicine_name: string;
  from_facility_id: string;
  from_facility_code: string;
  to_facility_id: string;
  to_facility_code: string;
  via_relay_facility_id: string | null;
  batch_id: string;
  quantity_base: number;
  received_qty_base: number;
  status: string;
  source_stock_version: number;
  proposed_by: string;
  approved_by: string | null;
  is_break_glass: boolean;
  break_glass_reason: string | null;
  expires_at: string | null;
  narrative: string;
  evidence: Record<string, unknown>;
}

export interface ProcurementItem {
  id: string;
  facility_id: string;
  medicine_id: string;
  recommended_qty_base: number;
  inbound_transfer_offset: number;
  total_cost: number;
  savings_inr: number;
  status: string;
}

export interface FacilityItem {
  id: string;
  code: string;
  name: string;
  tier: string;
  region: string;
  has_cold_chain: boolean;
  is_cold_chain_verified: boolean;
}

export interface MedicineItem {
  id: string;
  sku: string;
  name: string;
  base_unit: string;
  ven_class: string;
  requires_cold_chain: boolean;
  unit_cost: number;
  moq_base_units: number;
}

export interface WhatIfResponse {
  outbreak_surge_pct: number;
  lead_time_delay_days: number;
  impacts: Array<{
    facility_code: string;
    medicine_sku: string;
    baseline_dos: number;
    simulated_dos: number;
    baseline_safety_stock: number;
    simulated_safety_stock: number;
  }>;
  simulated_transfers: Array<{
    medicine_sku: string;
    from: string;
    to: string;
    via: string | null;
    quantity_base: number;
  }>;
}

export class ApiProblemError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string, detail: string) {
    super(detail);
    this.status = status;
    this.code = code;
  }
}

class MemoryAuthSession {
  accessToken: string | null = null;
  csrfToken: string | null = null;
  expiresAtMs = 0;

  clear(): void {
    this.accessToken = null;
    this.csrfToken = null;
    this.expiresAtMs = 0;
  }
}

export const authSession = new MemoryAuthSession();

async function request<T>(path: string, init: RequestInit = {}, retryOn401 = true): Promise<T> {
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (authSession.accessToken) {
    headers.set("Authorization", `Bearer ${authSession.accessToken}`);
  }
  const resp = await fetch(path, { ...init, headers, credentials: "include" });
  if (resp.status === 401 && retryOn401 && authSession.csrfToken) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      return request<T>(path, init, false);
    }
  }
  if (!resp.ok) {
    const errBody = (await resp.json().catch(() => ({}))) as {
      code?: string;
      detail?: string;
    };
    throw new ApiProblemError(
      resp.status,
      errBody.code ?? "HTTP_ERROR",
      errBody.detail ?? `Request failed (${resp.status})`
    );
  }
  const ct = resp.headers.get("content-type") ?? "";
  if (ct.includes("application/pdf")) {
    return (await resp.blob()) as unknown as T;
  }
  return (await resp.json()) as T;
}

export async function tryRefreshSession(): Promise<boolean> {
  if (!authSession.csrfToken) return false;
  const resp = await fetch("/api/v1/auth/refresh", {
    method: "POST",
    credentials: "include",
    headers: { "X-CSRF-Token": authSession.csrfToken }
  });
  if (!resp.ok) return false;
  const data = (await resp.json()) as {
    access_token: string;
    csrf_token: string;
    expires_in: number;
  };
  authSession.accessToken = data.access_token;
  authSession.csrfToken = data.csrf_token;
  authSession.expiresAtMs = Date.now() + data.expires_in * 1000;
  return true;
}

export const api = {
  async login(username: string, password: string): Promise<AuthUser> {
    const data = await request<{
      access_token: string;
      csrf_token: string;
      expires_in: number;
      user: AuthUser;
    }>(
      "/api/v1/auth/login",
      { method: "POST", body: JSON.stringify({ username, password }) },
      false
    );
    authSession.accessToken = data.access_token;
    authSession.csrfToken = data.csrf_token;
    authSession.expiresAtMs = Date.now() + data.expires_in * 1000;
    return data.user;
  },
  async logout(): Promise<void> {
    await request("/api/v1/auth/logout", { method: "POST" }, false).catch(() => {});
    authSession.clear();
  },
  getDashboard(limit = 25): Promise<DashboardSummary> {
    return request(`/api/v1/dashboard/summary?limit=${limit}`);
  },
  getFacilities(): Promise<FacilityItem[]> {
    return request("/api/v1/facilities");
  },
  getMedicines(): Promise<MedicineItem[]> {
    return request("/api/v1/medicines");
  },
  createMedicine(payload: {
    sku: string;
    name: string;
    inn_group?: string;
    base_unit: string;
    ven_class: "V" | "E" | "N";
    requires_cold_chain: boolean;
    unit_cost: number;
    moq_base_units?: number;
    facility_id: string;
    initial_stock_base: number;
    daily_demand: number;
    safety_stock: number;
    batch_number?: string;
    expiry_days?: number;
  }): Promise<{
    id: string;
    sku: string;
    name: string;
    facility_code: string;
    on_hand_base: number;
  }> {
    return request("/api/v1/medicines", {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },
  getTransfers(lang: "en" | "hi"): Promise<TransferItem[]> {
    return request(`/api/v1/transfers?lang=${lang}`);
  },
  getProcurement(): Promise<ProcurementItem[]> {
    return request("/api/v1/procurement");
  },
  activateFixture(fixtureId: string): Promise<{ fixture_id: string }> {
    return request(`/api/v1/fixtures/${fixtureId}/activate`, { method: "POST" });
  },
  recompute(): Promise<Record<string, unknown>> {
    return request("/api/v1/intelligence/recompute", {
      method: "POST",
      body: JSON.stringify({ force_full: false })
    });
  },
  updatePosition(payload: {
    facility_id: string;
    medicine_id: string;
    on_hand_base: number;
    daily_demand: number;
    safety_stock: number;
    reference_id?: string;
  }): Promise<{
    facility_code: string;
    medicine_sku: string;
    on_hand_base: number;
    daily_demand: number;
    safety_stock: number;
  }> {
    return request("/api/v1/positions/update", {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },
  postLedgerEvent(
    payload: {
      facility_id: string;
      medicine_id: string;
      batch_id: string | null;
      movement_type: string;
      quantity_delta_base: number;
      reference_id: string;
      client_occurred_at: string;
    },
    idempotencyKey: string
  ): Promise<Record<string, unknown>> {
    return request("/api/v1/ledger/events", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload)
    });
  },
  requestStepUp(transferId: string): Promise<{ single_use_code: string; challenge_digest: string }> {
    return request(`/api/v1/transfers/${transferId}/step-up`, { method: "POST" });
  },
  approveTransfer(transferId: string, stepUpCode: string): Promise<{ status: string }> {
    return request(`/api/v1/transfers/${transferId}/approve`, {
      method: "POST",
      body: JSON.stringify({ step_up_code: stepUpCode })
    });
  },
  breakGlassApprove(
    transferId: string,
    cosignerUsername: string,
    cosignerPassword: string,
    reason: string
  ): Promise<{ status: string }> {
    return request(`/api/v1/transfers/${transferId}/break-glass`, {
      method: "POST",
      body: JSON.stringify({
        cosigner_username: cosignerUsername,
        cosigner_password: cosignerPassword,
        reason
      })
    });
  },
  donorConfirm(transferId: string): Promise<{ status: string }> {
    return request(`/api/v1/transfers/${transferId}/donor-confirm`, { method: "POST" });
  },
  dispatchTransfer(transferId: string): Promise<{ status: string }> {
    return request(`/api/v1/transfers/${transferId}/dispatch`, { method: "POST" });
  },
  receiveTransfer(transferId: string, receivedQtyBase: number): Promise<{ status: string }> {
    return request(`/api/v1/transfers/${transferId}/receive`, {
      method: "POST",
      body: JSON.stringify({ received_qty_base: receivedQtyBase })
    });
  },
  fetchTransferPdf(transferId: string): Promise<Blob> {
    return request(`/api/v1/transfers/${transferId}/document.pdf`);
  },
  runWhatIf(outbreakSurgePct: number, leadTimeDelayDays: number): Promise<WhatIfResponse> {
    return request("/api/v1/simulator/what-if", {
      method: "POST",
      body: JSON.stringify({
        outbreak_surge_pct: outbreakSurgePct,
        lead_time_delay_days: leadTimeDelayDays
      })
    });
  },
  verifyAudit(): Promise<{
    valid: boolean;
    entries_verified: number;
    checkpoint_verified: boolean;
    failure_code: string | null;
  }> {
    return request("/api/v1/audit-logs/verify");
  },
  setDelegation(delegateToUsername: string | null): Promise<{ delegated_to: string | null }> {
    return request("/api/v1/auth/delegate", {
      method: "POST",
      body: JSON.stringify({ delegate_to_username: delegateToUsername })
    });
  }
};
