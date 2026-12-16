"""#135/#208: const ties are hidden from Diamond by default; PLURIBUS_VENDOR_KEEP_CONST=1 keeps them."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import efb_oracle  # noqa: E402
import verilog  # noqa: E402

DATA = dict(net_name_map={}, net_desc_map={}, net_freq_map={}, const_net_map={}, net_stats_map={},
            net_role_map={}, cell_clkname_map={}, ff_q_cell_map={}, cell_name_map={}, pads=[],
            all_nets=["n1582"], sim_const_map={"n1582": 1})


def _fuzz(tmp_path, monkeypatch, keep):
    if keep:
        monkeypatch.setenv("PLURIBUS_VENDOR_KEEP_CONST", "1")
    else:
        monkeypatch.delenv("PLURIBUS_VENDOR_KEEP_CONST", raising=False)
    fv = tmp_path / "fuzz.v"
    fv.write_text("module t;\n" + "\n".join(verilog.emit_wires(DATA)) + "\nendmodule\n")
    efb_oracle.mark_vendor_synth(fv)
    return fv


def _pp(fv):
    """Preprocessed text as the vendor tool sees it."""
    r = subprocess.run(["iverilog", "-E", "-o", "/dev/stdout", str(fv)], capture_output=True, text=True, check=True)
    return r.stdout


def test_default_hides_tie(tmp_path, monkeypatch):
    fv = _fuzz(tmp_path, monkeypatch, keep=False)
    assert fv.read_text().startswith("`define PLURIBUS_VENDOR_SYNTH")
    assert "1'b1" not in _pp(fv)


def test_keep_const_emits_tie(tmp_path, monkeypatch):
    fv = _fuzz(tmp_path, monkeypatch, keep=True)
    assert "PLURIBUS_VENDOR_SYNTH" not in fv.read_text().split("`ifndef")[0]
    assert "assign n1582 = 1'b1;" in _pp(fv)
