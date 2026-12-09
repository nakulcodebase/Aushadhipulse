"""Lightweight repository secret scanner (complement to gitleaks)."""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Private Key Header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Postgres URL with creds", re.compile(r"postgres(?:ql)?://[^:\s]+:[^@\s]+@(?!(?:CHANGE_ME_USER|placeholder_user))")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Generic Bearer/API Secret", re.compile(r"(?:sk_live|ghp_|gho_|xoxb-)[A-Za-z0-9_]{12,}")),
]

EXCLUDED_FILES = {".env.example", "backend/scripts/secret_scan.py"}


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[2]
    try:
        git_bin = shutil.which("git")
        if git_bin is None:
            raise FileNotFoundError("git not found")
        out = subprocess.check_output([git_bin, "ls-files"], cwd=root, text=True)  # noqa: S603
        files = [root / line for line in out.splitlines() if line]
    except Exception:
        files = [
            p
            for p in root.rglob("*")
            if p.is_file()
            and ".venv" not in p.parts
            and "node_modules" not in p.parts
            and ".git" not in p.parts
        ]

    findings: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if rel in EXCLUDED_FILES or not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        findings.extend(
            f"{rel}: matched {label}: {m.group(0)[:24]}..."
            for label, pat in PATTERNS
            for m in pat.finditer(text)
        )

    if findings:
        for f in findings:
            print(f"[SECRET SCAN FAIL] {f}", file=sys.stderr)
        return 1
    print(f"Secret scan passed ({len(files)} files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
