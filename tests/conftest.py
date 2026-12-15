"""Tag every collected test with its family marker (scripts/test_families.py), so `pytest -m altera` works."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import test_families as TF  # noqa: E402


def pytest_configure(config):
    for fam, spec in TF.FAMILIES.items():
        config.addinivalue_line("markers", f"{fam}: {spec['title']} test (table: scripts/test_families.py)")


def pytest_collection_modifyitems(items):
    owner = {f: TF.files(f) for f in TF.FAMILIES}
    for item in items:
        rel = str(Path(item.fspath).relative_to(REPO))
        for fam, fs in owner.items():
            if rel in fs:
                item.add_marker(fam)
