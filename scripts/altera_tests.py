"""Canonical Altera (Cyclone IV/V) test list. Read by dev.py (test / test-altera) and tests/test_altera_split.py.

Everything not matched here belongs to the Lattice+engine suite.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# repo-relative globs; directories end in "/"
ALTERA_GLOBS = [
    "tests/cycloneiv_clean/",
    "tests/cyclonev_clean/",
    "tests/test_cycloneiv_*.py",
    "tests/test_cyclonev_*.py",
    "tests/ref_cycloneiv_decompress.py",
    "tests/test_bit_hunter.py",
    "tests/test_microcode_disasm.py",
    "tests/test_banned_inputs.py",
    "tests/test_rules_ledger.py",
    "tests/test_reversing_facts.py",
]


def altera_paths() -> list[str]:
    out: list[str] = []
    for g in ALTERA_GLOBS:
        out += sorted(str(p.relative_to(REPO)) for p in REPO.glob(g.rstrip("/")))
    return out


def ignore_args() -> list[str]:
    return [f"--ignore={p}" for p in altera_paths()]
