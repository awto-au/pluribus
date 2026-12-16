"""Concurrent gate runs must not share compare outputs (#242)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))


def _run_gate(monkeypatch, tmp_path, tag, pid, sets=("old",)):
    import machxo2_gate as G
    cmds = []

    class R:
        returncode = 1      # stop right after the first compare launch

    monkeypatch.setattr(G, "dirs", lambda: {"old": ("t/old", "c/old"), "cov": ("t/cov", "c/cov")})
    monkeypatch.setattr(G.subprocess, "run", lambda cmd, **kw: (cmds.append(cmd), R())[1])
    monkeypatch.setattr(G, "REPO", str(tmp_path))
    monkeypatch.setattr(G.os, "getpid", lambda: pid)
    monkeypatch.setattr(sys, "argv", ["g", "--tag", tag, "--sets", *sets, "--corpus-root", "/nonexistent"])
    G.main()
    return cmds[0]


def test_two_runs_get_private_result_dirs(monkeypatch, tmp_path):
    a = _run_gate(monkeypatch, tmp_path, "same", 111)
    b = _run_gate(monkeypatch, tmp_path, "same", 222, sets=("cov",))
    ra, rb = a[a.index("--result-dir") + 1], b[b.index("--result-dir") + 1]
    assert ra != rb
    for r in (ra, rb):
        assert "/tmp/ocmp/" in r and "/nonexistent" not in r     # never inside the shared corpus tree


def test_atomic_write_leaves_no_partial(tmp_path):
    import machxo2_oracle_compare as M
    p = str(tmp_path / "_compare_summary.json")
    M.atomic_write(p, "x")
    M.atomic_write(p, "yy")
    assert open(p).read() == "yy" and os.listdir(tmp_path) == ["_compare_summary.json"]
