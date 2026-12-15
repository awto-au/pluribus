"""Every tests/ file belongs to exactly one family in scripts/test_families.py; every glob matches something."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import test_families as TF  # noqa: E402


def _all_test_files():
    return {str(p.relative_to(REPO)) for p in (REPO / "tests").rglob("*.py") if p.name not in TF.NOT_TESTS}


def test_every_test_file_has_exactly_one_family():
    bad = {f: TF.family_of_test(f) for f in sorted(_all_test_files()) if len(TF.family_of_test(f)) != 1}
    assert not bad, f"unassigned (empty list) or multiply assigned test files: {bad}"


def test_every_glob_matches_something():
    dead = [g for fam, s in TF.FAMILIES.items() for g in s["tests"] if not TF._expand(g)]
    assert not dead, f"globs matching nothing: {dead}"
