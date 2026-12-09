"""Programmatic W3C WCAG 2.2 AA relative luminance & contrast ratio verifier."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class ColorTokenPair:
    """Foreground/background pair with minimum required WCAG 2.2 AA contrast ratio."""

    token_name: str
    theme: str
    fg_hex: str
    bg_hex: str
    min_ratio: float


TOKEN_PAIRS: tuple[ColorTokenPair, ...] = (
    ColorTokenPair("Primary Body Text", "light", "#0F172A", "#FFFFFF", 4.5),
    ColorTokenPair("Primary Body Text", "dark", "#F8FAFC", "#0B1120", 4.5),
    ColorTokenPair("Secondary Text", "light", "#475569", "#FFFFFF", 4.5),
    ColorTokenPair("Secondary Text", "dark", "#CBD5E1", "#0B1120", 4.5),
    ColorTokenPair("Critical Risk Badge", "light", "#991B1B", "#FEF2F2", 4.5),
    ColorTokenPair("Critical Risk Badge", "dark", "#FCA5A5", "#450A0A", 4.5),
    ColorTokenPair("Warning Risk Badge", "light", "#92400E", "#FFFBEB", 4.5),
    ColorTokenPair("Warning Risk Badge", "dark", "#FCD34D", "#451A03", 4.5),
    ColorTokenPair("Healthy Status Badge", "light", "#065F46", "#ECFDF5", 4.5),
    ColorTokenPair("Healthy Status Badge", "dark", "#6EE7B7", "#064E3B", 4.5),
    ColorTokenPair("Focus Ring & Chart Marks", "light", "#1D4ED8", "#FFFFFF", 3.0),
    ColorTokenPair("Focus Ring & Chart Marks", "dark", "#60A5FA", "#0B1120", 3.0),
    ColorTokenPair("Primary Button", "light", "#FFFFFF", "#1D4ED8", 4.5),
    ColorTokenPair("Primary Button", "dark", "#0B1120", "#60A5FA", 4.5),
)


def _srgb_channel(byte_val: int) -> float:
    s = byte_val / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """Compute W3C WCAG 2.x relative luminance."""
    cleaned = hex_color.lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color}")
    r = _srgb_channel(int(cleaned[0:2], 16))
    g = _srgb_channel(int(cleaned[2:4], 16))
    b = _srgb_channel(int(cleaned[4:6], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute exact W3C contrast ratio (L1 + 0.05) / (L2 + 0.05)."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify WCAG 2.2 AA W3C contrast ratios")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if any pair fails")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args()

    results: list[dict[str, object]] = []
    failed = False
    for pair in TOKEN_PAIRS:
        ratio = round(contrast_ratio(pair.fg_hex, pair.bg_hex), 2)
        passed = ratio >= pair.min_ratio
        if not passed:
            failed = True
        results.append(
            {
                "token": pair.token_name,
                "theme": pair.theme,
                "fg": pair.fg_hex,
                "bg": pair.bg_hex,
                "ratio": ratio,
                "min_required": pair.min_ratio,
                "pass": passed,
            }
        )

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"{'Token':<26} {'Theme':<6} {'FG':<8} {'BG':<8} {'Ratio':>8} {'Min':>6} {'Status'}")
        print("-" * 74)
        for r in results:
            status = "PASS" if r["pass"] else "FAIL"
            print(
                f"{r['token']!s:<26} {r['theme']!s:<6} {r['fg']!s:<8} {r['bg']!s:<8} "
                f"{r['ratio']:>7.2f}:1 {r['min_required']:>5.1f} {status}"
            )

    if args.check and failed:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
