"""REGSET (reset/power-up value) reaches the DB and the emitters; primitive-netlist mode (#135).

- lift: REGSET absent = bits.db default SET -> ffs.dtype "SET"; explicit RESET -> "RESET".
- --prim-netlist: LUT4 / PFUMX / L6MUX21 / FD1* primitives (no RTL for LSE to restructure).
No Diamond needed.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

# slice C REG0: REGSET absent (default SET); slice B REG0: RESET
SPEC = """.device LCMXO2-1200

.tile R4C21:PLC
arc: CLK0 V00B0100
arc: CLK1 V00B0100
arc: LSR0 V00T0100
arc: V00B0100 E1_H02W0401
arc: V00T0100 F5
arc: E1_H01E0001 Q4
arc: E1_H01E0101 Q2
word: SLICEA.K0.INIT 0011001100110011
word: SLICEB.K0.INIT 0000000011110000
enum: SLICEA.GSR DISABLED
enum: SLICEB.GSR DISABLED
enum: SLICEB.REG0.REGSET RESET
"""


def _data(rows, luts=()):
    nets = {n: n for r in rows for n in r[1:6] if n}
    return {"ffs": rows, "luts": list(luts), "net_name_map": {}, "const_net_map": {}, "cell_name_map": {},
            "cell_clkname_map": {}, "ff_q_wire_map": {r[0]: r[4] for r in rows}, "port_names": set(),
            "output_port_names": set(), "pads": [], "ff_dtype_map": {}, "all_nets": nets}


def test_lifter_stores_regset_as_dtype(tmp_path):
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        L = ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")
    p = tmp_path / "t.config"
    p.write_text(SPEC)
    d = L.recover_netlist(L.parse_config(str(p)))
    by = {ff["name"]: ff["dtype"] for ff in d.ffs}
    assert by and by["ff_r4c20_C0"] == "SET" and by["ff_r4c20_B0"] == "RESET", by


def test_prim_netlist_cells():
    import verilog
    rows = [("a", "clk", None, "d", "q1", None), ("b", "clk", "ce", "d", "q2", None),
            ("c", "clk", None, "d", "q3", "rst"), ("e", "clk", "ce", "d", "q4", "rst"),
            ("f", "clk", None, "d", "q5", None)]
    data = _data(rows)
    data["ff_dtype_map"] = {"e": "SET", "f": "SET"}
    ff = "\n".join(verilog.emit_ffs_prim(data))
    assert "FD1S3AX" in ff and "FD1P3AX" in ff and "FD1S3IX" in ff
    assert "FD1P3JX" in ff and ".PD(rst)" in ff and ".SP(ce)" in ff          # sync preset + CE
    assert "FD1S3BX" in ff and ".PD(1'b0)" in ff                              # SET with no LSR
    luts = [("lut_x", "1100101011001010", "a", "b", "c", "d", None, None, "z1", None),
            ("ofx0_r1c1_A", "1100101011001010", "f", "f1", "m", None, None, None, "z2", None),
            ("ofx1_r1c1_A", "1100101011001010", "fa", "fb", "m", None, None, None, "z3", None)]
    lu = "\n".join(verilog.emit_luts_prim(_data(rows, luts)))
    assert ".init(16'hcaca)" in lu
    assert "PFUMX u_ofx0_r1c1_A (.ALUT(f1), .BLUT(f), .C0(m), .Z(z2))" in lu
    assert "L6MUX21 u_ofx1_r1c1_A (.D0(fa), .D1(fb), .SD(m), .Z(z3))" in lu
