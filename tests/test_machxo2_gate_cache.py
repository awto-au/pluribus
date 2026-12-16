"""gate_cache keys cover every input: a changed lifter/helper/data/oracle/bit file must give a new key."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import gate_cache as GC  # noqa: E402


def _tree(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "lifters").mkdir()
    (tmp_path / "lifters" / "__init__.py").write_text("")
    (tmp_path / "lifters" / "lift.py").write_text("X = 1\n")
    (tmp_path / "scripts" / "helper.py").write_text("Y = 1\n")
    (tmp_path / "scripts" / "unrelated.py").write_text("Z = 1\n")
    (tmp_path / "scripts" / "entry.py").write_text("import helper\ndef f():\n    from lifters import lift\n")
    return tmp_path


def _fp(root):
    GC.REPO = str(root)
    GC._SEARCH = (str(root / "scripts"), str(root))
    GC._file_hash.clear()
    return GC.code_fingerprint(str(root / "scripts" / "entry.py"))


def test_closure_follows_lazy_and_package_imports(tmp_path):
    r = _tree(tmp_path)
    _fp(r)
    names = {os.path.relpath(f, r) for f in GC.import_closure(str(r / "scripts" / "entry.py"))}
    assert names == {"scripts/entry.py", "scripts/helper.py", "lifters/__init__.py", "lifters/lift.py"}


def test_changed_lifter_or_helper_invalidates(tmp_path):
    r = _tree(tmp_path)
    base = _fp(r)
    assert _fp(r) == base
    (r / "lifters" / "lift.py").write_text("X = 2\n")
    f2 = _fp(r)
    assert f2 != base
    (r / "scripts" / "helper.py").write_text("Y = 2\n")
    assert _fp(r) != f2


def test_unrelated_script_keeps_key(tmp_path):
    r = _tree(tmp_path)
    base = _fp(r)
    (r / "scripts" / "unrelated.py").write_text("Z = 2\n")
    assert _fp(r) == base


def test_design_key_covers_oracle_and_bit(tmp_path):
    r = _tree(tmp_path)
    fp = _fp(r)
    o, b = tmp_path / "oracle.json", tmp_path / "x.bit"
    o.write_text("{}")
    b.write_bytes(b"\0\1")
    k = GC.design_key(fp, str(o), str(b))
    GC._file_hash.clear()
    assert GC.design_key(fp, str(o), str(b)) == k
    b.write_bytes(b"\0\2")
    GC._file_hash.clear()
    assert GC.design_key(fp, str(o), str(b)) != k


def test_data_tree_change_invalidates(tmp_path, monkeypatch):
    r = _tree(tmp_path)
    (r / "db").mkdir()
    (r / "db" / "bits.db").write_text("a")
    GC.REPO = str(r)
    GC._SEARCH = (str(r / "scripts"), str(r))
    GC._file_hash.clear()
    e = str(r / "scripts" / "entry.py")
    k1 = GC.code_fingerprint(e, data_paths=("db",))
    (r / "db" / "bits.db").write_text("b")
    GC._file_hash.clear()
    assert GC.code_fingerprint(e, data_paths=("db",)) != k1


def test_extra_strings_invalidate(tmp_path):
    r = _tree(tmp_path)
    GC.REPO = str(r)
    GC._SEARCH = (str(r / "scripts"), str(r))
    GC._file_hash.clear()
    e = str(r / "scripts" / "entry.py")
    assert GC.code_fingerprint(e, extra=("claims-a",)) != GC.code_fingerprint(e, extra=("claims-b",))
    assert GC.code_fingerprint(e, extra=("claims-a",)) == GC.code_fingerprint(e, extra=("claims-a",))
