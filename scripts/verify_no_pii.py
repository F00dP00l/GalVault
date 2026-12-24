#!/usr/bin/env python3
"""
Generic Pre-Commit Privacy & Secret Audit Scanner for GalVault.

Checks a repository directory for:
1. Forbidden runtime/private filenames (databases, logs, private configs, archives).
2. Generic PII/environment leak patterns (Windows user paths, private RFC1918 LAN IPs,
   generic credential tokens).
3. Optional user-supplied external blocklist file (--blocklist-file), which should
   always be stored OUTSIDE the git repository!

Usage:
    python scripts/verify_no_pii.py
    python scripts/verify_no_pii.py --root . --blocklist-file /path/outside/repo/blocklist.txt
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import List, Tuple

FORBIDDEN_FILENAMES = {
    "config.json",
    "library_seeds.json",
    "packs_config.json",
    "galvault.db",
    "agent.log",
    "rootfs.tar",
    ".env",
}

FORBIDDEN_EXTENSIONS = {
    ".db",
    ".sqlite",
    ".sqlite3",
    ".log",
    ".tar",
    ".tgz",
    ".7z",
    ".rar",
    ".zip",
    ".iso",
}

GENERIC_REGEX_CHECKS: List[Tuple[str, re.Pattern[str]]] = [
    ("Windows user home path", re.compile(r"[A-Za-z]:\\Users\\[^\s\\\"'<>]+", re.IGNORECASE)),
    ("Private IPv4 (RFC1918 Class C)", re.compile(r"\b192" + r"\.168\.\d{1,3}\.\d{1,3}\b")),
    ("Private IPv4 (10.x.x.x)", re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")),
    ("Private IPv4 (172.16-31.x.x)", re.compile(r"\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

IGNORED_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules"}


def load_blocklist(path: str) -> List[str]:
    terms: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                terms.append(s)
    return terms


def audit_directory(root_dir: str, extra_terms: List[str]) -> List[str]:
    findings: List[str] = []
    self_path = os.path.abspath(__file__)

    for cur_root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for fn in sorted(files):
            full = os.path.join(cur_root, fn)
            rel = os.path.relpath(full, root_dir).replace("\\", "/")
            low_fn = fn.lower()
            ext = os.path.splitext(low_fn)[1]

            if low_fn in FORBIDDEN_FILENAMES or ext in FORBIDDEN_EXTENSIONS:
                findings.append(f"[FORBIDDEN FILE] {rel}")
                continue

            # Skip self when running generic regex patterns that describe patterns
            if os.path.abspath(full) == self_path:
                continue

            try:
                with open(full, "r", encoding="utf-8", errors="ignore") as f:
                    for lineno, line in enumerate(f, start=1):
                        for label, rx in GENERIC_REGEX_CHECKS:
                            m = rx.search(line)
                            if m:
                                findings.append(f"[{label}] {rel}:{lineno} -> {m.group(0)}")
                        for term in extra_terms:
                            if term.lower() in line.lower():
                                findings.append(f"[BLOCKLIST] {rel}:{lineno} -> matched custom term")
            except OSError as exc:
                findings.append(f"[READ ERROR] {rel}: {exc}")

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit repository for accidental PII or secrets.")
    parser.add_argument(
        "--root",
        default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        help="Repository root directory to scan (default: repo root)",
    )
    parser.add_argument(
        "--blocklist-file",
        default="",
        help="Optional path to an external blocklist file (one term per line, outside git)",
    )
    args = parser.parse_args()

    extra_terms: List[str] = []
    if args.blocklist_file:
        extra_terms = load_blocklist(args.blocklist_file)

    findings = audit_directory(os.path.abspath(args.root), extra_terms)
    if findings:
        print(f"FAIL: Found {len(findings)} potential privacy/secret issue(s):")
        for item in findings:
            print("  -", item)
        return 1

    print(f"PASS: 0 privacy/secret findings in {os.path.abspath(args.root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
