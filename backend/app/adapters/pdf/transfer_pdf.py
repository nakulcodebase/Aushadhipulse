"""Pure-Python printable Transfer Proposal & Gate Pass PDF renderer (fpdf2)."""

from __future__ import annotations

from dataclasses import dataclass

from fpdf import FPDF


@dataclass(frozen=True)
class TransferGatePassData:
    """Structured fields rendered onto printable Transfer Gate Pass PDF."""

    proposal_id: str
    status: str
    medicine_sku: str
    medicine_name: str
    ven_class: str
    from_facility_code: str
    from_facility_name: str
    via_relay_code: str | None
    to_facility_code: str
    to_facility_name: str
    batch_number: str
    expiry_date: str
    quantity_display: str
    source_stock_version: int
    proposed_by: str
    approved_by: str | None
    is_break_glass: bool
    break_glass_cosigner: str | None
    narrative_summary: str
    generated_at: str


def _ascii_safe(text_val: str) -> str:
    """Normalize non-Latin-1 glyphs cleanly for built-in PDF Helvetica font."""
    replacements = {"\u20b9": "INR ", "\u2192": "->", "\u2013": "-", "\u2014": "-"}
    out = text_val
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out.encode("latin-1", errors="replace").decode("latin-1")


def render_transfer_gate_pass_pdf(data: TransferGatePassData) -> bytes:
    """Generate a formal printable Transfer Proposal & Gate Pass PDF using pure-Python fpdf2."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", style="B", size=15)
    pdf.cell(
        0,
        9,
        _ascii_safe("AushadhiPulse - Inter-Facility Medicine Transfer Gate Pass"),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    pdf.set_font("Helvetica", size=9)
    meta = (
        f"Proposal ID: {data.proposal_id} | Status: {data.status} | Generated: {data.generated_at}"
    )
    pdf.cell(0, 6, _ascii_safe(meta), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 7, _ascii_safe("1. Medicine & Batch Allocation"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    rows = [
        ("Medicine", f"{data.medicine_name} ({data.medicine_sku}) [VEN: {data.ven_class}]"),
        ("Quantity", data.quantity_display),
        ("Batch / Expiry", f"{data.batch_number} (Expires: {data.expiry_date})"),
        (
            "Corridor",
            f"{data.from_facility_code} ({data.from_facility_name}) -> "
            + (f"Relay {data.via_relay_code} -> " if data.via_relay_code else "")
            + f"{data.to_facility_code} ({data.to_facility_name})",
        ),
        ("Stock Version", str(data.source_stock_version)),
    ]
    for label, val in rows:
        pdf.cell(42, 6, _ascii_safe(f"{label}:"), border=1)
        pdf.cell(0, 6, _ascii_safe(val), border=1, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 7, _ascii_safe("2. Clinical & Wastage Rationale"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 5.5, _ascii_safe(data.narrative_summary), border=1)

    pdf.ln(4)
    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(
        0, 7, _ascii_safe("3. Governance & Physical Sign-Off Block"), new_x="LMARGIN", new_y="NEXT"
    )
    pdf.set_font("Helvetica", size=9.5)
    signers = f"Proposed By: {data.proposed_by} | Approved By: {data.approved_by or 'PENDING'}"
    pdf.cell(0, 6, _ascii_safe(signers), new_x="LMARGIN", new_y="NEXT")
    if data.is_break_glass:
        bg_line = f"BREAK-GLASS OVERRIDE CO-SIGNER: {data.break_glass_cosigner}"
        pdf.cell(0, 6, _ascii_safe(bg_line), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    for role_lbl in [
        "Donor Pharmacist (Batch & Expiry Verified)",
        "Dispatching Facility Manager",
        "Receiving Pharmacist (Count & Integrity Check)",
    ]:
        pdf.cell(95, 10, _ascii_safe(role_lbl), border=1)
        pdf.cell(
            0,
            10,
            _ascii_safe("Signature / Date / Seal: ______________________"),
            border=1,
            new_x="LMARGIN",
            new_y="NEXT",
        )

    return bytes(pdf.output())
