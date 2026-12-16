"""eclkiso3 generator (#216): every shape has LOCATEd ECLKSYNCA, a DLLDELC on the same pad, and a cell-twin entry."""
import importlib.util
import pathlib

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_eclkiso3_generates_four_shapes(tmp_path, monkeypatch):
    g = _load("machxo2_eclkiso3_specimens")
    monkeypatch.setattr("sys.argv", ["x", str(tmp_path)])
    g.OUT = str(tmp_path)
    g.main()
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == 4 and all(n.startswith("iso3_") for n in names)
    for n in names:
        v = (tmp_path / n / "src" / "top.v").read_text()
        lpf = (tmp_path / n / "placement.lpf").read_text()
        assert "ECLKSYNCA ue0" in v and "DLLDELC u_del (.CLKI(ec0)" in v
        assert 'LOCATE COMP "ue0"' in lpf
        # twin drops this line from run.tcl: must not be the first or last LPF line
        first, last = lpf.splitlines()[0], lpf.splitlines()[-1]
        assert "ue0" not in first and "ue0" not in last
