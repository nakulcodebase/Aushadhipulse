"""Phase-2 channel adapter ports (ports/interfaces ONLY; adapters deferred to Phase 2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class VerifiedChannelMessage:
    """Inbound stock report verified by carrier signature + signed device token (no 4-digit PIN)."""

    channel: str  # "SMS" | "WHATSAPP" | "VOICE_OCR"
    carrier_sender_id: str
    device_signature: str
    facility_code: str
    medicine_sku: str
    quantity_base: int
    occurred_at: datetime


@dataclass(frozen=True)
class ColdChainTelemetryReading:
    """Phase-2 IoT cold-chain logger payload."""

    facility_code: str
    sensor_id: str
    temperature_celsius: float
    recorded_at: datetime
    excursion_detected: bool


class SmsWhatsappIntakePort(Protocol):
    """Phase-2 Port: Carrier-verified SMS/WhatsApp stock intake (not implemented in MVP)."""

    def verify_and_parse(self, raw_payload: bytes, signature_header: str) -> VerifiedChannelMessage:
        """Verify carrier webhook signature + device token and return structured message."""
        ...


class VoiceOcrIntakePort(Protocol):
    """Phase-2 Port: Voice/OCR stock capture adapter (not implemented in MVP)."""

    def extract_stock_report(self, media_bytes: bytes, mime_type: str) -> VerifiedChannelMessage:
        """Extract structured stock report requiring human confirmation before ledger commit."""
        ...


class IoTColdChainTelemetryPort(Protocol):
    """Phase-2 Port: Real-time 2-8C fridge telemetry ingestion (not implemented in MVP)."""

    def latest_reading(self, facility_code: str) -> ColdChainTelemetryReading | None:
        """Fetch latest signed cold-chain temperature reading."""
        ...
