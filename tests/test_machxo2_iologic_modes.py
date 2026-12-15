"""IOLOGIC gearing + IREG_OREG register lift (#204): mode/enum set -> primitive + wiring.

Fixtures are decoded.config of the Diamond 3.14 diamond-fuzz targets named in each case; expected
lane wires come from their Diamond routing reports (oracle.json).  No Diamond needed.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
FIX = os.path.join(ROOT, "tests", "fixtures")


@pytest.fixture(scope="module")
def env():
    try:
        import toolchain
        db = toolchain.trellis_dbroot()
        os.environ.setdefault("TRELLIS_DBROOT", db)
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift("LCMXO2-1200"), db
    except Exception as exc:
        pytest.skip(f"trellis database unavailable: {exc}")


def cells(env, name):
    from lifters import machxo2_ioddr as IO
    lift, db = env
    pc = lift.parse_config(os.path.join(FIX, f"machxo2_iol_{name}.config"))
    seen = []

    def resolve(r, c, w):
        seen.append(w)
        return f"{w}@{r},{c}"
    out = IO.cells(pc, resolve, lambda *_a: "PIN", lambda r, c, L, d: f"pad_{d}", db)
    return out, seen


@pytest.mark.parametrize("name,prim", [
    ("ifs1p3dx_bank0", "IFS1P3DX"), ("ifs1p3jx_bank0", "IFS1P3JX"), ("ifs1s1b_bank0", "IFS1S1B"),
    ("ofs1p3ix_bank0", "OFS1P3IX"), ("ofs1p3bx_bank2", "OFS1P3BX"),
    ("oddrx2e_bank0", "ODDRX2E"), ("oddrx4b_bank0", "ODDRX4B"), ("oddrx71a_bank0", "ODDRX71A"),
    ("iddrx2e_bank2", "IDDRX2E"), ("iddrx4b_bank2", "IDDRX4B"), ("iddrx71a_bank2", "IDDRX71A")])
def test_mode_maps_to_primitive(env, name, prim):
    cs, _ = cells(env, name)
    assert [c["prim"] for c in cs] == [prim], cs


def test_ifs_pins(env):
    (c,), _ = cells(env, "ifs1p3dx_bank0")
    assert c["pins"]["D"]["net"] == "pad_in" and c["pins"]["SP"]["const"] == 1
    assert c["pins"]["Q"]["net"].startswith("JF1@")          # JINB
    assert "CD" in c["pins"] and "PD" not in c["pins"]
    (c,), _ = cells(env, "ifs1p3jx_bank0")
    assert "PD" in c["pins"]


def test_ofs_drives_pad(env):
    (c,), _ = cells(env, "ofs1p3ix_bank0")
    assert c["pins"]["Q"]["pad_pin"] == "PIN" and c["pins"]["D"]["net"] == "pad_out"


def test_oddr4_lane_wires(env):
    (c,), seen = cells(env, "oddrx4b_bank0")
    assert sorted(c["pins"]) == sorted(["SCLK", "ECLK", "RST", "Q"] + [f"D{i}" for i in range(8)])
    for i, w in enumerate(["JA0", "JB0", "JA1", "JB1", "JD0", "JD1", "JD2", "JD3"]):
        if i:
            assert c["pins"][f"D{i}"]["net"] and c["pins"][f"D{i}"]["net"].startswith(w + "@"), (i, w)
    assert c["params"]["GSR"] == "DISABLED"


def test_lvds71_selects_x71a(env):
    assert cells(env, "oddrx71a_bank0")[0][0]["prim"] == "ODDRX71A"
    assert "D7" not in cells(env, "oddrx71a_bank0")[0][0]["pins"]


def test_iddr4_lane_wires(env):
    (c,), _ = cells(env, "iddrx4b_bank2")
    want = ["JQ4", "JQ5", "JQ6", "JQ7", "JF4", "JF0", "JF5", "JF1"]
    for i, w in enumerate(want):
        n = c["pins"][f"Q{i}"]["net"]
        assert n is None or n.startswith(w + "@"), (i, w, n)
    assert sum(c["pins"][f"Q{i}"]["net"] is not None for i in range(8)) == 8


def test_no_cell_on_plain_pad(env):
    from lifters import machxo2_ioddr as IO
    lift, db = env
    pc = lift.parse_config(os.path.join(FIX, "machxo2_ddr_in_B.config"))
    cs = IO.cells(pc, lambda *a: None, lambda *a: "P", lambda *a: "n", db)
    assert all(c["prim"] in ("IDDRXE", "ODDRXE") for c in cs)


def test_verilog_emits_primitives(env):
    import verilog
    cs, _ = cells(env, "ofs1p3ix_bank0")
    cs += cells(env, "oddrx4b_bank0")[0] + cells(env, "ifs1p3dx_bank0")[0]
    data = {"hard_ip": [(c["name"], c["prim"], c["params"], c["pins"], c["not_lifted"]) for c in cs],
            "net_name_map": {}, "const_net_map": {}}
    text = "\n".join(verilog.emit_oddrs(data) + verilog.emit_oddr_modules(data))
    for prim in ("OFS1P3IX", "ODDRX4B", "IFS1P3DX"):
        assert f"{prim} #(.GSR(" in text and f"module {prim} " in text, prim
    assert ".SP(1'b1)" in text and ".CD(1'b0)" in text
    assert data["oddr_pad_q"] == {"PIN": "oddr_r0c0_iologica_q"} or len(data["oddr_pad_q"]) == 1


# ---- coverage4 specimens (#205): slot C gearing, input+output register slot, fabric CE, L/R edges ----
def test_slot_c_gearing_lanes(env):
    (c,), _ = cells(env, "gear_oddrx2e_C_T")
    assert c["prim"] == "ODDRX2E" and c["name"].endswith("IOLOGICC")
    for i, w in enumerate(["JD0", "JD1", "JD2", "JD3"]):
        assert c["pins"][f"D{i}"]["net"].startswith(w + "@"), (i, w)
    (c,), _ = cells(env, "gear_iddrx2e_C_B")
    assert c["prim"] == "IDDRX2E"
    for i, w in enumerate(["JQ4", "JQ5", "JQ6", "JQ7"]):
        assert c["pins"][f"Q{i}"]["net"].startswith(w + "@"), (i, w)


def test_slot_with_input_and_output_register(env):
    cs, _ = cells(env, "both_L")
    by = {c["name"].rsplit("_IOLOGIC", 1)[1]: c for c in cs}
    assert sorted(by) == ["C", "C_IN"], sorted(by)
    assert by["C"]["prim"].startswith("OFS1P3") and by["C_IN"]["prim"].startswith("IFS1P3")
    assert by["C"]["pins"]["Q"]["pad_pin"] == "PIN"
    assert by["C_IN"]["pins"]["Q"]["net"].startswith("JF")        # JIN on the left edge (JF3 W1_JIND)


@pytest.mark.parametrize("name", ["ifsce_R", "ifsce_T"])
def test_fabric_ce_input_register(env, name):
    cs, _ = cells(env, name)
    ifs = [c for c in cs if c["prim"].startswith("IFS1P3")]
    ofs = [c for c in cs if c["prim"].startswith("OFS1P3")]
    assert len(ifs) == 2 and len(ofs) == 2, [c["prim"] for c in cs]
    for c in ifs:
        assert c["pins"]["SP"]["net"] and c["pins"]["SP"].get("const") is None, c["name"]
        assert c["pins"]["Q"]["net"], c["name"]      # Q wire resolved on the R edge too (JF3 E1_JIND)


def test_delaye_only_slot_is_a_delay_cell_not_a_register(env):
    """coverage6 delay_delaye_A0: INDD<L> routed, LSRIMUX set without any input-register sign (#212)."""
    cs, _ = cells(env, "delaye_a0")
    assert [c["prim"] for c in cs] == ["DELAYE"]
    assert cs[0]["pins"]["A"]["net"] == "pad_PIN"
