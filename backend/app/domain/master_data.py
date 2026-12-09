"""Canonical medicine master data, facility metadata, VEN tiers, and UoM conversions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class VenClass(StrEnum):
    """WHO/NHM Vital-Essential-Nonessential clinical criticality tier."""

    V = "V"
    E = "E"
    N = "N"

    @property
    def weight(self) -> float:
        """Clinical objective weight for redistribution and procurement."""
        return {"V": 3.0, "E": 2.0, "N": 1.0}[self.value]

    @property
    def service_level(self) -> float:
        """Target cycle service level quantile."""
        return {"V": 0.99, "E": 0.95, "N": 0.90}[self.value]

    @property
    def z_score(self) -> float:
        """Normal quantile z-score corresponding to target service level."""
        return {"V": 2.33, "E": 1.65, "N": 1.28}[self.value]

    @property
    def approval_ttl_hours(self) -> int:
        """Severity-based approval lock TTL (4h Vital, 24h Essential/Non-essential)."""
        return 4 if self is VenClass.V else 24


class AwareClass(StrEnum):
    """WHO AWaRe antibiotic stewardship classification."""

    ACCESS = "ACCESS"
    WATCH = "WATCH"
    RESERVE = "RESERVE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class FacilityTier(StrEnum):
    """Rural Indian public health facility hierarchy."""

    SHC = "SHC"
    PHC = "PHC"
    CHC = "CHC"


@dataclass(frozen=True)
class Medicine:
    """Canonical medicine master record."""

    id: UUID
    sku: str
    name: str
    inn_group: str
    synonyms: tuple[str, ...]
    base_unit: str
    units_per_pack: int
    pack_label: str
    ven_class: VenClass
    aware_class: AwareClass
    requires_cold_chain: bool
    is_controlled: bool
    min_shelf_life_days: int
    unit_cost: float
    moq_base_units: int
    max_transfer_units_per_dispatch: int | None = None

    @property
    def horizon_days(self) -> int:
        """Calibrated redistribution horizon: 7d cold-chain biologics, 14d ambient."""
        return 7 if self.requires_cold_chain else 14

    def packs_to_base(self, packs: int) -> int:
        """Convert pack count to base dispensing units."""
        if packs < 0:
            raise ValueError("packs must be non-negative")
        return packs * self.units_per_pack

    def format_quantity(self, quantity_base: int) -> str:
        """Format base units alongside whole-pack representation."""
        if self.units_per_pack > 1 and quantity_base % self.units_per_pack == 0:
            packs = quantity_base // self.units_per_pack
            return f"{packs} {self.pack_label} ({quantity_base} {self.base_unit})"
        return f"{quantity_base} {self.base_unit}"


@dataclass(frozen=True)
class Facility:
    """Health facility metadata and ring-fenced budgets."""

    id: UUID
    code: str
    name: str
    tier: FacilityTier
    region: str
    has_cold_chain: bool
    is_cold_chain_verified: bool
    is_controlled_licensed: bool
    catchment_pop: int
    procurement_budget_remaining: float
    transport_budget_remaining: float
    last_verified_at: datetime | None = None


def resolve_medicine_by_term(medicines: tuple[Medicine, ...], query: str) -> Medicine | None:
    """Resolve a medicine by exact SKU, name, INN group, or synonym (case-insensitive)."""
    needle = query.strip().lower()
    if not needle:
        return None
    for med in medicines:
        if med.sku.lower() == needle or med.name.lower() == needle:
            return med
        if med.inn_group.lower() == needle:
            return med
        if any(s.lower() == needle for s in med.synonyms):
            return med
    return None
