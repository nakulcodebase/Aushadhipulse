"""Two-stage MILP redistribution optimizer with 2-hop Vital relays and greedy ATP fallback."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import Facility, Medicine, VenClass
from app.domain.ports.solver import LinearConstraint, MilpSpec, SolverPort


@dataclass(frozen=True)
class TransportLane:
    """Direct 1-hop inter-facility transport lane."""

    id: UUID
    from_facility_id: UUID
    to_facility_id: UUID
    distance_km: float
    transit_days: int
    fixed_cost: float
    cost_per_unit: float
    max_units_per_dispatch: int
    min_lot_units: int = 1
    cold_chain_capable: bool = True


@dataclass(frozen=True)
class RelayCorridor:
    """Precomputed 2-hop cross-dock relay corridor (Donor -> Hub -> Recipient) for Vital meds."""

    id: UUID
    donor_facility_id: UUID
    hub_facility_id: UUID
    dest_facility_id: UUID
    total_distance_km: float
    total_transit_days: int
    fixed_cost: float
    cost_per_unit: float
    max_units_per_dispatch: int
    min_lot_units: int = 1
    cold_chain_capable: bool = True


@dataclass(frozen=True)
class FacilityMedicineState:
    """Snapshot of a facility's position, batches, forecast, and confidence."""

    facility: Facility
    position: StockPosition
    batches: tuple[InventoryBatch, ...]
    daily_demand: float
    safety_stock: int
    confidence: float
    projected_expiry_by_batch: dict[UUID, float] = field(default_factory=dict)


@dataclass(frozen=True)
class GuardrailBlock:
    """Explicit record explaining why a candidate donor or arc was blocked."""

    facility_id: UUID
    target_facility_id: UUID | None
    reason_code: str
    detail: str


@dataclass(frozen=True)
class CandidateTransfer:
    """Optimal or fallback transfer allocation for a single batch along an arc."""

    medicine_id: UUID
    from_facility_id: UUID
    to_facility_id: UUID
    via_relay_facility_id: UUID | None
    relay_corridor_id: UUID | None
    lane_id: UUID
    batch_id: UUID
    batch_number: str
    quantity_base: int
    transit_days: int
    distance_km: float
    transport_cost: float
    donor_wastage_saved_units: float


@dataclass(frozen=True)
class Stage1Result:
    """Stage-1 per-medicine optimization result."""

    medicine_id: UUID
    transfers: tuple[CandidateTransfer, ...]
    guardrail_blocks: tuple[GuardrailBlock, ...]
    used_greedy_fallback: bool
    solve_time_ms: float
    solver_name: str
    objective_value: float | None
    weighted_wastage: float
    total_donor_wastage: float
    total_recipient_overstock_wastage: float


@dataclass(frozen=True)
class VehicleRouteSpec:
    """Physical leg vehicle capacity envelope for Stage-2 consolidation."""

    id: UUID
    from_facility_id: UUID
    to_facility_id: UUID
    max_weight_kg: float
    max_volume_m3: float
    cold_box_slots: int


@dataclass(frozen=True)
class ConsolidatedLegPlan:
    """Stage-2 packed leg assignment and utilization flags."""

    from_facility_id: UUID
    to_facility_id: UUID
    transfers: tuple[CandidateTransfer, ...]
    total_units: int
    total_weight_kg: float
    total_volume_m3: float
    total_transport_cost: float
    capacity_exceeded: bool
    budget_exceeded: bool


@dataclass(frozen=True)
class TwoStageOptimizationResult:
    """Combined Stage-1 + Stage-2 output after feedback re-solve iterations."""

    stage1_by_medicine: dict[UUID, Stage1Result]
    consolidated_legs: tuple[ConsolidatedLegPlan, ...]
    feedback_iterations: int


@dataclass(frozen=True)
class _ArcCandidate:
    arc_id: UUID
    donor_id: UUID
    hub_id: UUID | None
    dest_id: UUID
    relay_corridor_id: UUID | None
    distance_km: float
    transit_days: int
    fixed_cost: float
    cost_per_unit: float
    max_units: int
    min_lot: int
    cold_chain_capable: bool


def _empty_stage1_result(
    medicine_id: UUID,
    blocks: list[GuardrailBlock],
    solver_name: str,
) -> Stage1Result:
    """Construct an empty pruned Stage1Result."""
    return Stage1Result(
        medicine_id=medicine_id,
        transfers=(),
        guardrail_blocks=tuple(blocks),
        used_greedy_fallback=False,
        solve_time_ms=0.0,
        solver_name=solver_name,
        objective_value=0.0,
        weighted_wastage=0.0,
        total_donor_wastage=0.0,
        total_recipient_overstock_wastage=0.0,
    )


def _block_if(
    condition: bool,
    blocks: list[GuardrailBlock],
    facility_id: UUID,
    target_id: UUID | None,
    reason_code: str,
    detail: str,
) -> bool:
    """Append a GuardrailBlock and return True when condition triggers."""
    if condition:
        blocks.append(GuardrailBlock(facility_id, target_id, reason_code, detail))
        return True
    return False


def _has_verified_fridge(st: FacilityMedicineState) -> bool:
    return st.facility.has_cold_chain and st.facility.is_cold_chain_verified


def _is_cold_chain_feasible(
    donor: FacilityMedicineState,
    dest: FacilityMedicineState,
    hub: FacilityMedicineState | None,
    arc: _ArcCandidate,
    blocks: list[GuardrailBlock],
) -> bool:
    """Verify cold-chain integrity across donor, carrier arc, optional relay hub, and recipient."""
    if _block_if(
        not _has_verified_fridge(donor),
        blocks,
        donor.facility.id,
        dest.facility.id,
        "COLD_CHAIN_UNVERIFIED",
        f"Donor {donor.facility.code} cold chain unverified",
    ):
        return False
    if _block_if(
        not arc.cold_chain_capable,
        blocks,
        donor.facility.id,
        dest.facility.id,
        "LANE_NO_COLD_CHAIN",
        f"Lane {donor.facility.code}->{dest.facility.code} lacks cold chain",
    ):
        return False
    if hub is not None and _block_if(
        not _has_verified_fridge(hub),
        blocks,
        donor.facility.id,
        dest.facility.id,
        "HUB_COLD_CHAIN_UNVERIFIED",
        f"Relay hub {hub.facility.code} cold chain unverified",
    ):
        return False
    return not _block_if(
        not _has_verified_fridge(dest),
        blocks,
        donor.facility.id,
        dest.facility.id,
        "COLD_CHAIN_UNVERIFIED",
        f"{dest.facility.code} fridge unverified; emergency cold-box required",
    )


def _is_arc_feasible(
    med: Medicine,
    donor: FacilityMedicineState,
    dest: FacilityMedicineState,
    hub: FacilityMedicineState | None,
    arc: _ArcCandidate,
    blocks: list[GuardrailBlock],
) -> bool:
    """Verify operational guardrails (confidence, cold-chain, licensing) for an arc."""
    if _block_if(
        donor.position.outbound_frozen or donor.confidence < 0.60,
        blocks,
        donor.facility.id,
        dest.facility.id,
        "LOW_CONFIDENCE_QUARANTINED",
        f"{donor.facility.code} outbound frozen (confidence={donor.confidence:.2f})",
    ):
        return False
    if _block_if(
        dest.confidence < 0.60,
        blocks,
        donor.facility.id,
        dest.facility.id,
        "RECIPIENT_LOW_CONFIDENCE",
        f"{dest.facility.code} confidence {dest.confidence:.2f} < 0.60",
    ):
        return False
    if med.requires_cold_chain and not _is_cold_chain_feasible(donor, dest, hub, arc, blocks):
        return False
    if med.is_controlled:
        if _block_if(
            not dest.facility.is_controlled_licensed,
            blocks,
            donor.facility.id,
            dest.facility.id,
            "CONTROLLED_UNLICENSED",
            f"Recipient {dest.facility.code} not licensed for controlled medicine",
        ):
            return False
        if hub is not None and not hub.facility.is_controlled_licensed:
            return False
    return True


def _build_candidate_transfer(
    medicine_id: UUID,
    arc: _ArcCandidate,
    batch: InventoryBatch,
    donor_state: FacilityMedicineState,
    qty: int,
) -> CandidateTransfer:
    """Create a CandidateTransfer and compute donor expiry wastage prevented."""
    proj_exp = donor_state.projected_expiry_by_batch.get(batch.id, 0.0)
    saved = min(float(qty), proj_exp)
    return CandidateTransfer(
        medicine_id=medicine_id,
        from_facility_id=arc.donor_id,
        to_facility_id=arc.dest_id,
        via_relay_facility_id=arc.hub_id,
        relay_corridor_id=arc.relay_corridor_id,
        lane_id=arc.arc_id,
        batch_id=batch.id,
        batch_number=batch.batch_number,
        quantity_base=qty,
        transit_days=arc.transit_days,
        distance_km=arc.distance_km,
        transport_cost=round(arc.fixed_cost + arc.cost_per_unit * qty, 2),
        donor_wastage_saved_units=round(saved, 2),
    )


def greedy_atp_fallback(
    medicine: Medicine,
    states_by_id: dict[UUID, FacilityMedicineState],
    atp_by_donor: dict[UUID, int],
    deficit_by_dest: dict[UUID, float],
    arcs: list[_ArcCandidate],
    today: date,
    min_arrival_shelf_life: int = 3,
) -> tuple[CandidateTransfer, ...]:
    """Deterministic ATP-bounded greedy fallback when MILP times out without incumbent."""
    remaining_atp = dict(atp_by_donor)
    remaining_batch = {
        b.id: b.unreserved_base
        for s in states_by_id.values()
        for b in s.batches
        if not b.is_quarantined
    }
    ordered_dests = sorted(
        deficit_by_dest.keys(),
        key=lambda d_id: (
            states_by_id[d_id].position.on_hand_base / max(0.05, states_by_id[d_id].daily_demand)
        ),
    )
    transfers: list[CandidateTransfer] = []
    for dest_id in ordered_dests:
        need = max(0, math.ceil(deficit_by_dest[dest_id]))
        if need <= 0:
            continue
        dest_arcs = sorted(
            (a for a in arcs if a.dest_id == dest_id),
            key=lambda a: (0 if a.hub_id is None else 1, a.distance_km),
        )
        for arc in dest_arcs:
            if need <= 0:
                break
            need = _allocate_greedy_arc(
                medicine.id,
                arc,
                states_by_id[arc.donor_id],
                need,
                remaining_atp,
                remaining_batch,
                today,
                min_arrival_shelf_life,
                transfers,
            )
    return tuple(transfers)


def _allocate_greedy_arc(
    medicine_id: UUID,
    arc: _ArcCandidate,
    donor_state: FacilityMedicineState,
    need: int,
    remaining_atp: dict[UUID, int],
    remaining_batch: dict[UUID, int],
    today: date,
    min_arrival_shelf_life: int,
    transfers: list[CandidateTransfer],
) -> int:
    """Allocate FEFO batches greedily along one candidate arc and return remaining need."""
    avail_atp = remaining_atp.get(arc.donor_id, 0)
    if avail_atp <= 0:
        return need
    batches = sorted(
        (b for b in donor_state.batches if not b.is_quarantined and remaining_batch[b.id] > 0),
        key=lambda b: b.expiry_date,
    )
    arc_cap = arc.max_units
    for batch in batches:
        if need <= 0 or avail_atp <= 0 or arc_cap <= 0:
            break
        if (batch.expiry_date - today).days - arc.transit_days < min_arrival_shelf_life:
            continue
        qty = min(need, avail_atp, remaining_batch[batch.id], arc_cap)
        if qty < arc.min_lot:
            continue
        remaining_atp[arc.donor_id] -= qty
        avail_atp -= qty
        remaining_batch[batch.id] -= qty
        arc_cap -= qty
        need -= qty
        transfers.append(_build_candidate_transfer(medicine_id, arc, batch, donor_state, qty))
    return need


def _partition_donors_and_recipients(
    facility_states: tuple[FacilityMedicineState, ...],
    horizon: int,
    blocks: list[GuardrailBlock],
) -> tuple[dict[UUID, int], dict[UUID, float]]:
    """Classify each facility into surplus donor ATP or recipient demand deficit."""
    atp_by_donor: dict[UUID, int] = {}
    deficit_by_dest: dict[UUID, float] = {}
    for st in facility_states:
        need_h = st.daily_demand * horizon + float(st.safety_stock)
        atp_raw = float(st.position.on_hand_base - st.position.reserved_base) - need_h
        if atp_raw >= 1.0:
            if not _block_if(
                st.position.outbound_frozen or st.confidence < 0.60,
                blocks,
                st.facility.id,
                None,
                "LOW_CONFIDENCE_QUARANTINED",
                f"{st.facility.code} outbound frozen (conf={st.confidence:.2f})",
            ):
                atp_by_donor[st.facility.id] = math.floor(atp_raw)
        else:
            gap = need_h - float(st.position.on_hand_base + st.position.in_transit_base)
            if gap > 0.0:
                deficit_by_dest[st.facility.id] = gap
            _block_if(
                atp_raw < 0.0,
                blocks,
                st.facility.id,
                None,
                "DONOR_NEGATIVE_ATP",
                f"{st.facility.code} excluded as donor (ATP={atp_raw:.1f} < 0)",
            )
    return atp_by_donor, deficit_by_dest


def _collect_feasible_arcs(
    medicine: Medicine,
    states_by_id: dict[UUID, FacilityMedicineState],
    direct_lanes: tuple[TransportLane, ...],
    relay_corridors: tuple[RelayCorridor, ...],
    atp_by_donor: dict[UUID, int],
    deficit_by_dest: dict[UUID, float],
    blocks: list[GuardrailBlock],
) -> list[_ArcCandidate]:
    """Build feasible 1-hop arcs and conditional 2-hop Vital relay arcs."""
    feasible_arcs: list[_ArcCandidate] = []
    dests_with_direct: set[UUID] = set()

    for lane in direct_lanes:
        if lane.from_facility_id not in atp_by_donor or lane.to_facility_id not in deficit_by_dest:
            continue
        cand = _ArcCandidate(
            arc_id=lane.id,
            donor_id=lane.from_facility_id,
            hub_id=None,
            dest_id=lane.to_facility_id,
            relay_corridor_id=None,
            distance_km=lane.distance_km,
            transit_days=lane.transit_days,
            fixed_cost=lane.fixed_cost,
            cost_per_unit=lane.cost_per_unit,
            max_units=lane.max_units_per_dispatch,
            min_lot=lane.min_lot_units,
            cold_chain_capable=lane.cold_chain_capable,
        )
        if _is_arc_feasible(
            medicine,
            states_by_id[lane.from_facility_id],
            states_by_id[lane.to_facility_id],
            None,
            cand,
            blocks,
        ):
            feasible_arcs.append(cand)
            dests_with_direct.add(lane.to_facility_id)

    if medicine.ven_class is VenClass.V:
        for rc in relay_corridors:
            if (
                rc.donor_facility_id not in atp_by_donor
                or rc.dest_facility_id not in deficit_by_dest
                or rc.dest_facility_id in dests_with_direct
            ):
                continue
            hub_st = states_by_id.get(rc.hub_facility_id)
            if hub_st is None:
                continue
            cand = _ArcCandidate(
                arc_id=rc.id,
                donor_id=rc.donor_facility_id,
                hub_id=rc.hub_facility_id,
                dest_id=rc.dest_facility_id,
                relay_corridor_id=rc.id,
                distance_km=rc.total_distance_km,
                transit_days=rc.total_transit_days,
                fixed_cost=rc.fixed_cost,
                cost_per_unit=rc.cost_per_unit,
                max_units=rc.max_units_per_dispatch,
                min_lot=rc.min_lot_units,
                cold_chain_capable=rc.cold_chain_capable,
            )
            if _is_arc_feasible(
                medicine,
                states_by_id[rc.donor_facility_id],
                states_by_id[rc.dest_facility_id],
                hub_st,
                cand,
                blocks,
            ):
                feasible_arcs.append(cand)
    return feasible_arcs


class _Stage1MilpBuilder:
    """Cohesive MILP model builder for per-medicine batch-level redistribution."""

    def __init__(
        self,
        medicine: Medicine,
        states_by_id: dict[UUID, FacilityMedicineState],
        atp_by_donor: dict[UUID, int],
        deficit_by_dest: dict[UUID, float],
        feasible_arcs: list[_ArcCandidate],
        penalties: dict[UUID, float],
        today: date,
        min_arrival_shelf_life: int,
    ) -> None:
        self.medicine = medicine
        self.states_by_id = states_by_id
        self.atp_by_donor = atp_by_donor
        self.deficit_by_dest = deficit_by_dest
        self.feasible_arcs = feasible_arcs
        self.penalties = penalties
        self.today = today
        self.min_arrival_shelf_life = min_arrival_shelf_life

        self.obj: list[float] = []
        self.lb: list[float] = []
        self.ub: list[float] = []
        self.integrality: list[int] = []
        self.constraints: list[LinearConstraint] = []

        self.z_vars: dict[UUID, int] = {}
        self.ab_pairs: list[tuple[_ArcCandidate, InventoryBatch, int]] = []
        self.arc_flow_vars: dict[UUID, list[int]] = {a.arc_id: [] for a in feasible_arcs}
        self.donor_out_vars: dict[UUID, list[int]] = {d_id: [] for d_id in atp_by_donor}
        self.batch_out_vars: dict[UUID, list[int]] = {}
        self.dest_in_vars: dict[UUID, list[int]] = {r_id: [] for r_id in deficit_by_dest}
        self.dest_incoming_batches: dict[UUID, list[tuple[int, int]]] = {
            r_id: [] for r_id in deficit_by_dest
        }
        self.e_vars: list[int] = []
        self.w_vars: list[int] = []

    def add_var(self, c: float, l_b: float, u_b: float, is_int: int) -> int:
        idx = len(self.obj)
        self.obj.append(c)
        self.lb.append(l_b)
        self.ub.append(u_b)
        self.integrality.append(is_int)
        return idx

    def populate_flow_variables(self) -> bool:
        """Create binary arc selectors and integer semi-continuous batch flow variables."""
        for arc in self.feasible_arcs:
            if arc.arc_id not in self.z_vars:
                fixed = arc.fixed_cost + self.penalties.get(arc.arc_id, 0.0)
                self.z_vars[arc.arc_id] = self.add_var(fixed, 0.0, 1.0, 1)

        med_cap_override = self.medicine.max_transfer_units_per_dispatch
        for arc in self.feasible_arcs:
            donor_st = self.states_by_id[arc.donor_id]
            for batch in donor_st.batches:
                if batch.is_quarantined or batch.unreserved_base <= 0:
                    continue
                arr_deadline = (batch.expiry_date - self.today).days - arc.transit_days
                if arr_deadline < self.min_arrival_shelf_life:
                    continue
                med_cap = med_cap_override if med_cap_override is not None else arc.max_units
                max_flow = min(
                    arc.max_units,
                    med_cap,
                    batch.unreserved_base,
                    self.atp_by_donor[arc.donor_id],
                )
                if max_flow < arc.min_lot:
                    continue
                self._register_arc_batch_var(arc, batch, arr_deadline, max_flow)

        return bool(self.ab_pairs)

    def _register_arc_batch_var(
        self, arc: _ArcCandidate, batch: InventoryBatch, arr_deadline: int, max_flow: int
    ) -> None:
        days_to_exp = max(0, (batch.expiry_date - self.today).days)
        x_idx = self.add_var(arc.cost_per_unit + 1e-4 * float(days_to_exp), 0.0, float(max_flow), 1)
        y_idx = self.add_var(0.05 + 1e-4 * arc.distance_km, 0.0, 1.0, 1)
        self.ab_pairs.append((arc, batch, x_idx))
        self.arc_flow_vars[arc.arc_id].append(x_idx)
        self.donor_out_vars[arc.donor_id].append(x_idx)
        self.batch_out_vars.setdefault(batch.id, []).append(x_idx)
        self.dest_in_vars[arc.dest_id].append(x_idx)
        self.dest_incoming_batches[arc.dest_id].append((arr_deadline, x_idx))

        self.constraints.append(
            LinearConstraint((x_idx, y_idx), (1.0, -float(arc.min_lot)), 0.0, float("inf"))
        )
        self.constraints.append(
            LinearConstraint((x_idx, y_idx), (1.0, -float(max_flow)), float("-inf"), 0.0)
        )
        self.constraints.append(
            LinearConstraint((y_idx, self.z_vars[arc.arc_id]), (1.0, -1.0), float("-inf"), 0.0)
        )

    def add_capacity_and_supply_constraints(self) -> None:
        """Enforce lane capacities, donor ATP safety stock floors, and lot conservation."""
        arc_by_id = {arc.arc_id: arc for arc in self.feasible_arcs}
        med_cap_override = self.medicine.max_transfer_units_per_dispatch
        for arc_id, x_list in self.arc_flow_vars.items():
            if not x_list:
                continue
            arc = arc_by_id[arc_id]
            med_cap = med_cap_override if med_cap_override is not None else arc.max_units
            arc_cap = float(min(arc.max_units, med_cap))
            self.constraints.append(
                LinearConstraint(
                    tuple([*x_list, self.z_vars[arc_id]]),
                    tuple([1.0 for _ in x_list] + [-arc_cap]),
                    float("-inf"),
                    0.0,
                )
            )
        for donor_id, x_list in self.donor_out_vars.items():
            if x_list:
                self.constraints.append(
                    LinearConstraint(
                        tuple(x_list),
                        tuple(1.0 for _ in x_list),
                        float("-inf"),
                        float(self.atp_by_donor[donor_id]),
                    )
                )
        for b_id, x_list in self.batch_out_vars.items():
            donor_batch = next(
                b for s in self.states_by_id.values() for b in s.batches if b.id == b_id
            )
            self.constraints.append(
                LinearConstraint(
                    tuple(x_list),
                    tuple(1.0 for _ in x_list),
                    float("-inf"),
                    float(donor_batch.unreserved_base),
                )
            )

    def add_deficit_and_wastage_constraints(self) -> None:
        """Add piecewise inverse-DOS shortage penalties and asymmetric expiry wastage balance."""
        pi_short = 50.0 * max(1.0, self.medicine.unit_cost)
        total_atp = float(sum(self.atp_by_donor.values()))
        total_deficit = float(sum(self.deficit_by_dest.values()))
        inv_dos = {
            r_id: 1.0
            / max(
                0.25,
                self.states_by_id[r_id].position.on_hand_base
                / max(0.05, self.states_by_id[r_id].daily_demand),
            )
            for r_id in self.deficit_by_dest
        }
        sum_inv_dos = sum(inv_dos.values())

        for r_id, gap in self.deficit_by_dest.items():
            d_rate = max(1.0, self.states_by_id[r_id].daily_demand)
            base_pen = self.medicine.ven_class.weight * pi_short / d_rate
            tier1_cap = (
                min(gap, round(total_atp * (inv_dos[r_id] / sum_inv_dos)))
                if total_atp < total_deficit and sum_inv_dos > 0.0
                else gap
            )
            tier2_cap = max(0.0, gap - tier1_cap)
            u1_idx = self.add_var(base_pen, 0.0, float(tier1_cap), 0)
            u2_idx = self.add_var(base_pen * 0.75, 0.0, float(tier2_cap), 0)
            x_in = self.dest_in_vars[r_id]
            if x_in:
                self.constraints.append(
                    LinearConstraint(
                        tuple([*x_in, u1_idx, u2_idx]),
                        tuple([1.0 for _ in x_in] + [1.0, 1.0]),
                        float(gap),
                        float("inf"),
                    )
                )

        pi_exp = 1.0 * max(1.0, self.medicine.unit_cost)
        for donor_id in self.atp_by_donor:
            donor_st = self.states_by_id[donor_id]
            for batch in donor_st.batches:
                e_proj = donor_st.projected_expiry_by_batch.get(batch.id, 0.0)
                if e_proj <= 0.0:
                    continue
                e_idx = self.add_var(pi_exp, 0.0, float(e_proj), 0)
                self.e_vars.append(e_idx)
                x_list = self.batch_out_vars.get(batch.id, [])
                self.constraints.append(
                    LinearConstraint(
                        tuple([*x_list, e_idx]),
                        tuple([1.0 for _ in x_list] + [1.0]),
                        float(e_proj),
                        float("inf"),
                    )
                )

        # Erratum #5: cumulative bucketed recipient overstock guard (1.5x penalty)
        pi_rec_exp = 1.5 * pi_exp
        for r_id, incoming in self.dest_incoming_batches.items():
            if not incoming:
                continue
            dest_st = self.states_by_id[r_id]
            for dl in sorted({dl for dl, _ in incoming}):
                existing_before = sum(
                    b.unreserved_base
                    for b in dest_st.batches
                    if not b.is_quarantined and (b.expiry_date - self.today).days <= dl
                )
                absorbable = max(0.0, dest_st.daily_demand * max(0, dl) - float(existing_before))
                bucket_x = [x_idx for batch_dl, x_idx in incoming if batch_dl <= dl]
                w_idx = self.add_var(pi_rec_exp, 0.0, float("inf"), 0)
                self.w_vars.append(w_idx)
                self.constraints.append(
                    LinearConstraint(
                        tuple([*bucket_x, w_idx]),
                        tuple([1.0 for _ in bucket_x] + [-1.0]),
                        float("-inf"),
                        absorbable,
                    )
                )

    def build_spec(self) -> MilpSpec:
        """Assemble immutable MilpSpec for the solver port."""
        return MilpSpec(
            num_vars=len(self.obj),
            objective_coeffs=tuple(self.obj),
            lower_bounds=tuple(self.lb),
            upper_bounds=tuple(self.ub),
            integrality=tuple(self.integrality),
            constraints=tuple(self.constraints),
            time_limit_ms=300,
            relative_mip_gap=1e-6,
        )


def solve_stage1_medicine(
    medicine: Medicine,
    facility_states: tuple[FacilityMedicineState, ...],
    direct_lanes: tuple[TransportLane, ...],
    relay_corridors: tuple[RelayCorridor, ...],
    today: date,
    solver: SolverPort,
    shadow_penalties: dict[UUID, float] | None = None,
    min_arrival_shelf_life: int = 3,
) -> Stage1Result:
    """Build and solve Stage-1 MILP for a single medicine (with greedy ATP fallback)."""
    states_by_id = {s.facility.id: s for s in facility_states}
    blocks: list[GuardrailBlock] = []
    atp_by_donor, deficit_by_dest = _partition_donors_and_recipients(
        facility_states, medicine.horizon_days, blocks
    )
    if not atp_by_donor or not deficit_by_dest:
        return _empty_stage1_result(medicine.id, blocks, "pruned-no-imbalance")

    feasible_arcs = _collect_feasible_arcs(
        medicine,
        states_by_id,
        direct_lanes,
        relay_corridors,
        atp_by_donor,
        deficit_by_dest,
        blocks,
    )
    if not feasible_arcs:
        return _empty_stage1_result(medicine.id, blocks, "pruned-no-feasible-arcs")

    builder = _Stage1MilpBuilder(
        medicine=medicine,
        states_by_id=states_by_id,
        atp_by_donor=atp_by_donor,
        deficit_by_dest=deficit_by_dest,
        feasible_arcs=feasible_arcs,
        penalties=shadow_penalties or {},
        today=today,
        min_arrival_shelf_life=min_arrival_shelf_life,
    )
    if not builder.populate_flow_variables():
        return _empty_stage1_result(medicine.id, blocks, "pruned-no-eligible-batches")

    builder.add_capacity_and_supply_constraints()
    builder.add_deficit_and_wastage_constraints()
    sol = solver.solve(builder.build_spec())

    if not sol.feasible:
        fb_transfers = greedy_atp_fallback(
            medicine, states_by_id, atp_by_donor, deficit_by_dest, feasible_arcs, today
        )
        return Stage1Result(
            medicine_id=medicine.id,
            transfers=fb_transfers,
            guardrail_blocks=tuple(blocks),
            used_greedy_fallback=True,
            solve_time_ms=sol.solve_time_ms,
            solver_name=f"{sol.solver_name}+greedy-fallback",
            objective_value=None,
            weighted_wastage=0.0,
            total_donor_wastage=0.0,
            total_recipient_overstock_wastage=0.0,
        )

    transfers = tuple(
        _build_candidate_transfer(medicine.id, arc, batch, states_by_id[arc.donor_id], qty)
        for arc, batch, x_idx in builder.ab_pairs
        if (qty := round(sol.variable_values[x_idx])) > 0
    )
    total_donor_wastage = sum(sol.variable_values[idx] for idx in builder.e_vars)
    total_rec_wastage = sum(sol.variable_values[idx] for idx in builder.w_vars)
    weighted_wastage = total_donor_wastage + 1.5 * total_rec_wastage

    return Stage1Result(
        medicine_id=medicine.id,
        transfers=transfers,
        guardrail_blocks=tuple(blocks),
        used_greedy_fallback=False,
        solve_time_ms=sol.solve_time_ms,
        solver_name=sol.solver_name,
        objective_value=sol.objective_value,
        weighted_wastage=round(weighted_wastage, 4),
        total_donor_wastage=round(total_donor_wastage, 4),
        total_recipient_overstock_wastage=round(total_rec_wastage, 4),
    )


def consolidate_vehicle_routes(
    stage1_results: dict[UUID, Stage1Result],
    routes: tuple[VehicleRouteSpec, ...],
    facilities_by_id: dict[UUID, Facility],
    unit_weight_kg: float = 0.002,
    unit_volume_m3: float = 0.00001,
) -> tuple[tuple[ConsolidatedLegPlan, ...], set[UUID]]:
    """Stage 2: Pack Stage-1 transfers onto shared physical legs and flag saturated corridors."""
    route_by_leg = {(r.from_facility_id, r.to_facility_id): r for r in routes}
    by_leg: dict[tuple[UUID, UUID], list[CandidateTransfer]] = {}

    for res in stage1_results.values():
        for tr in res.transfers:
            if tr.via_relay_facility_id is not None:
                by_leg.setdefault((tr.from_facility_id, tr.via_relay_facility_id), []).append(tr)
                by_leg.setdefault((tr.via_relay_facility_id, tr.to_facility_id), []).append(tr)
            else:
                by_leg.setdefault((tr.from_facility_id, tr.to_facility_id), []).append(tr)

    plans: list[ConsolidatedLegPlan] = []
    saturated_arcs: set[UUID] = set()
    for (u_id, v_id), trs in by_leg.items():
        total_units = sum(t.quantity_base for t in trs)
        total_w = round(total_units * unit_weight_kg, 3)
        total_vol = round(total_units * unit_volume_m3, 5)
        total_cost = round(sum(t.transport_cost for t in trs), 2)
        route = route_by_leg.get((u_id, v_id))
        cap_exceeded = bool(
            route is not None and (total_w > route.max_weight_kg or total_vol > route.max_volume_m3)
        )
        donor_fac = facilities_by_id.get(u_id)
        budget_exceeded = bool(
            donor_fac is not None and total_cost > donor_fac.transport_budget_remaining
        )
        if cap_exceeded or budget_exceeded:
            for t in trs:
                saturated_arcs.add(t.lane_id)
        plans.append(
            ConsolidatedLegPlan(
                from_facility_id=u_id,
                to_facility_id=v_id,
                transfers=tuple(trs),
                total_units=total_units,
                total_weight_kg=total_w,
                total_volume_m3=total_vol,
                total_transport_cost=total_cost,
                capacity_exceeded=cap_exceeded,
                budget_exceeded=budget_exceeded,
            )
        )
    return tuple(plans), saturated_arcs


def run_two_stage_optimization(
    medicines: tuple[Medicine, ...],
    states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]],
    direct_lanes: tuple[TransportLane, ...],
    relay_corridors: tuple[RelayCorridor, ...],
    routes: tuple[VehicleRouteSpec, ...],
    facilities_by_id: dict[UUID, Facility],
    today: date,
    solver: SolverPort,
    max_feedback_iters: int = 2,
) -> TwoStageOptimizationResult:
    """Run Stage-1 MILP per medicine and Stage-2 consolidation with feedback re-solve."""
    shadow_penalties: dict[UUID, float] = {}
    stage1_by_med: dict[UUID, Stage1Result] = {}
    iterations = 0

    for med in medicines:
        st = states_by_med.get(med.id, ())
        stage1_by_med[med.id] = solve_stage1_medicine(
            med, st, direct_lanes, relay_corridors, today, solver, shadow_penalties
        )

    legs, saturated = consolidate_vehicle_routes(stage1_by_med, routes, facilities_by_id)
    while saturated and iterations < max_feedback_iters:
        iterations += 1
        for arc_id in saturated:
            shadow_penalties[arc_id] = shadow_penalties.get(arc_id, 0.0) + 50.0
        for med in medicines:
            st = states_by_med.get(med.id, ())
            stage1_by_med[med.id] = solve_stage1_medicine(
                med, st, direct_lanes, relay_corridors, today, solver, shadow_penalties
            )
        legs, saturated = consolidate_vehicle_routes(stage1_by_med, routes, facilities_by_id)

    return TwoStageOptimizationResult(
        stage1_by_medicine=stage1_by_med,
        consolidated_legs=legs,
        feedback_iterations=iterations,
    )
