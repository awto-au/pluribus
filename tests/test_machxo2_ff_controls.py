"""FF control recovery: LSR/CLK/CE input inverters and the GSR hard-IP input (#37).

Specimens: Diamond builds decoder_v01_2 (LSR1.LSRMUX INV) and asyncrst_v01_1
(GSR_INST driven by fabric, GSR.GSRMODE ACTIVE_HIGH, slice GSR ENABLED), minimal
tile subsets of their decoded .config.  No Diamond needed; skips without the trellis DB.
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

ASYNCRST = """.device LCMXO2-1200

.tile CIB_R1C6:CIB_CFG2
arc: JC4 H02W0001

.tile PT4:CFG0
enum: GSR.GSRMODE ACTIVE_HIGH

.tile R10C6:PLC
arc: CLK1 H00R0100
arc: H00L0300 V02N0301
arc: H00R0100 V02N0001
arc: M2 H00L0300
arc: V01S0100 Q2
word: SLICEB.K0.INIT 0000000000000000
word: SLICEB.K1.INIT 0000000000000000
enum: LSR1.LSRONMUX 0
enum: LSR1.SRMODE ASYNC
enum: SLICEB.REG0.REGSET RESET
enum: SLICEB.REG0.SD 0
"""

# decoder_v01_2 R4C21: LSR1.LSRMUX INV (slice B), slices A/C plain
LSRINV = """.device LCMXO2-1200

.tile R4C21:PLC
arc: B0 H02W0201
arc: B4 V02S0201
arc: B5 V02S0201
arc: C2 V02S0201
arc: C4 E1_H01W0000
arc: C5 E1_H01W0000
arc: CLK0 V00B0100
arc: CLK1 V00B0100
arc: CLK2 V00B0100
arc: D2 E1_H01W0100
arc: E1_H01E0001 Q4
arc: E1_H01E0101 Q2
arc: E1_H02E0301 Q3
arc: LSR0 V00T0100
arc: LSR1 V00B0300
arc: LSR2 V00B0300
arc: M3 V00T0300
arc: S1_V02S0001 Q0
arc: V00B0100 E1_H02W0401
arc: V00B0300 H02W0201
arc: V00T0100 F5
arc: V00T0300 F4
word: SLICEA.K0.INIT 0011001100110011
word: SLICEA.K1.INIT 0000000000000000
word: SLICEB.K0.INIT 0000000011110000
word: SLICEB.K1.INIT 0000000000000000
word: SLICEC.K0.INIT 1100000011000000
word: SLICEC.K1.INIT 1111001111110011
enum: LSR1.LSRMUX INV
enum: SLICEA.GSR DISABLED
enum: SLICEA.REG0.REGSET RESET
enum: SLICEB.GSR DISABLED
enum: SLICEB.REG0.REGSET RESET
enum: SLICEB.REG1.REGSET RESET
enum: SLICEB.REG1.SD 0
enum: SLICEC.GSR DISABLED
enum: SLICEC.REG0.REGSET RESET
"""


@pytest.fixture(scope="module")
def L():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


def _lift(L, tmp_path, text):
    p = tmp_path / "t.config"
    p.write_text(text)
    return L.recover_netlist(L.parse_config(str(p)))


def test_gsr_input_is_the_cib_pin_net(L, tmp_path):
    d = _lift(L, tmp_path, ASYNCRST)
    assert d.gsr and d.gsr["mode"] == "ACTIVE_HIGH"
    ff = d.ffs[0]
    assert ff["gsr"] == "ENABLED" and ff["gsr_mode"] == "ACTIVE_HIGH"
    # same net as the routing source that feeds CIB_CFG2.JC4
    assert ff["gsr_net"] == d.net_name[d.dsu.find(L.gkey(1, 5, "H02W0001"))]


def test_gsr_absent_when_hard_ip_unused(L, tmp_path):
    d = _lift(L, tmp_path, ASYNCRST.replace("enum: GSR.GSRMODE ACTIVE_HIGH\n", ""))
    assert d.gsr is None
    assert d.ffs[0]["gsr_net"] is None and d.ffs[0]["gsr_mode"] == "NONE"


def test_lsr_inverter_recorded_per_slice(L, tmp_path):
    d = _lift(L, tmp_path, LSRINV)
    slice_b = [ff for ff in d.ffs if "_B" in ff["name"]]
    assert slice_b and all(ff["lsr_inv"] for ff in slice_b)
    assert not any(ff["lsr_inv"] for ff in d.ffs if "_B" not in ff["name"])
    assert not any(ff["clk_inv"] or ff["ce_inv"] for ff in d.ffs)
    d = _lift(L, tmp_path, LSRINV.replace("enum: LSR1.LSRMUX INV\n", ""))
    assert not any(ff["lsr_inv"] for ff in d.ffs)


def test_emitted_netlist_carries_controls(L, tmp_path):
    from lifters import machxo2_lift as ML
    d = _lift(L, tmp_path, LSRINV)
    out = tmp_path / "r.v"
    ML.write_netlist_verilog(d, str(out), "t", "t")
    assert ".LSRINV(1)" in out.read_text()


TB = """module tb;
  reg CLK = 0, D = 0, LSR = 0, GSRP = 0;
  wire qg, qr;
  gold g (.CLK(CLK), .D(D), .LSR(LSR), .GSRP(GSRP), .Q(qg));
  gate r (.CLK(CLK), .D(D), .LSR(LSR), .GSRP(GSRP), .Q(qr));
  integer i, bad = 0;
  initial begin
    for (i = 0; i < 4000; i = i + 1) begin
      D = $random; LSR = ($random & 3) == 0; GSRP = ($random & 7) == 0;
      #1 CLK = ~CLK; #1;
      if (qg !== qr) bad = bad + 1;
    end
    if (bad) $display("MISMATCH %0d", bad); else $display("OK");
    $finish;
  end
endmodule
"""


@pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog missing")
@pytest.mark.parametrize("params,ref", [
    # LSR inverted: async reset when the pin is LOW
    ('.SRMODE("ASYNC"), .LSRINV(1)',
     "always @(posedge CLK or negedge LSR) if (!LSR) Q <= 0; else Q <= D;"),
    # sync mode, LSR inverted
    ('.SRMODE("LSR_OVER_CE"), .LSRINV(1)',
     "always @(posedge CLK) if (!LSR) Q <= 0; else Q <= D;"),
    # GSR ENABLED, ACTIVE_HIGH: pin high resets
    ('.SRMODE("ASYNC"), .GSR("ENABLED"), .GSRMODE("ACTIVE_HIGH")',
     "always @(posedge CLK or posedge GSRP) if (GSRP) Q <= 0; else Q <= D;"),
    # GSR DISABLED on the slice: pin ignored
    ('.SRMODE("ASYNC"), .GSR("DISABLED"), .GSRMODE("ACTIVE_HIGH")',
     "always @(posedge CLK) Q <= D;"),
    # GSR ACTIVE_LOW: pin low resets
    ('.SRMODE("ASYNC"), .GSR("ENABLED"), .GSRMODE("ACTIVE_LOW")',
     "always @(posedge CLK or negedge GSRP) if (!GSRP) Q <= 0; else Q <= D;"),
])
def test_rff_model_matches_reference(tmp_path, params, ref):
    from lifters import machxo2_lift as ML
    lsr = "LSR" if "LSRINV" in params else "1'b0"
    gold = "module gold(input CLK, D, LSR, GSRP, output reg Q);\n  initial Q = 0;\n  " + ref + "\nendmodule\n"
    gate = ("module gate(input CLK, D, LSR, GSRP, output Q);\n"
            "  RFF #(.REGSET(\"RESET\"), %s) u (.CLK(CLK), .CE(1'b1), .LSR(%s), .D(D), "
            ".GSRP(GSRP), .Q(Q));\nendmodule\n" % (params, lsr))
    (tmp_path / "e.v").write_text(ML._RECOVERED_PRIM_LIB + gold + gate + TB)
    sub = subprocess.run(["iverilog", "-g2012", "-o", "sim", "e.v"], cwd=tmp_path,
                         capture_output=True, text=True)
    assert sub.returncode == 0, sub.stderr
    out = subprocess.run(["vvp", "sim"], cwd=tmp_path, capture_output=True, text=True).stdout
    assert out.splitlines()[0] == "OK", out


def test_lifter_dtype_carries_lsr_inverter(L, tmp_path):
    d = _lift(L, tmp_path, LSRINV)
    dts = {ff["name"]: ff["dtype"] for ff in d.ffs if ff["lsr"] != "1'b0"}
    assert dts and all(("lsrinv=1" in v) == ("_B" in n) for n, v in dts.items()), dts
    assert not any("ceinv" in ff["dtype"] or "clkinv" in ff["dtype"] for ff in d.ffs)


def _emit(dtype):
    import verilog
    rows = [("c", "clk", "ce", "d", "q", "rst")]
    nets = {n: n for n in ("clk", "ce", "d", "q", "rst")}
    data = {"ffs": rows, "luts": [], "net_name_map": {}, "const_net_map": {}, "cell_name_map": {},
            "cell_clkname_map": {}, "ff_q_wire_map": {"c": "q"}, "port_names": set(),
            "output_port_names": set(), "pads": [], "ff_dtype_map": {"c": dtype}, "all_nets": nets}
    return "\n".join(verilog.emit_ffs(data))


def test_emit_ffs_applies_control_inverters():
    plain = _emit("RESET")
    assert "if (rst)" in plain and "__inv" not in plain
    inv = _emit("RESET;lsrinv=1;ceinv=1")
    assert "assign rst__inv = ~rst;" in inv and "assign ce__inv = ~ce;" in inv
    assert "\n    assign rst__inv = ~rst;" in inv   # line-start assign: machxo2_rtl.parse only reads those
    assert "if (rst__inv)" in inv and "else if (ce__inv)" in inv and "if (rst)" not in inv
    assert "assign clk__inv" not in inv
