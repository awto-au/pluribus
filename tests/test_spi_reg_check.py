"""Expectation evaluators + loader of scripts/spi_reg_check.py (no simulator needed)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import spi_reg_check as c  # noqa: E402


def clk_trace(ds_bits, t0=100.0, per=20.0):
    ds, clk = [(0.0, "0")], [(0.0, "0")]
    for i, b in enumerate(ds_bits):
        t = t0 + i * per
        ds.append((t, str(b)))
        clk += [(t + 5, "1"), (t + 10, "0")]
    return ds, clk, t0 + len(ds_bits) * per


def test_595_msb_first_pass_and_wrong_order_fail():
    ds, clk, tl = clk_trace([1, 0, 1, 1, 0, 0, 1, 0])
    latch = [(0.0, "0"), (tl, "1")]
    s, _d, got = c.eval_595(ds, clk, latch, 0, tl + 50, 0xB2)
    assert s == "PASS" and got[7] == 1 and got[6] == 0
    assert c.eval_595(ds, clk, latch, 0, tl + 50, 0x4D)[0] == "FAIL"


def test_595_missing_latch_or_clock_fails():
    ds, clk, _tl = clk_trace([0] * 8)
    assert c.eval_595(ds, clk, [(0.0, "0")], 0, 1000, 0)[0] == "FAIL"
    assert c.eval_595(ds, [(0.0, "0")], [(0.0, "0")], 0, 1000, 0)[0] == "FAIL"


def pwm(duty, periods=4, per=100.0):
    ev = [(0.0, "0")]
    for i in range(periods):
        ev += [(i * per, "1"), (i * per + duty * per, "0")]
    ev.append((periods * per, "1"))
    return ev, periods * per


def test_duty_measure():
    ev, end = pwm(0.3)
    assert c.eval_duty(ev, 0, end, 0.3)[0] == "PASS"
    assert c.eval_duty(ev, 0, end, 0.7)[0] == "FAIL"
    assert c.eval_duty([(0.0, "x")], 0, 100, 0.5)[0] == "FAIL"


def test_duty_formula_safe():
    assert c.duty_formula("1 - value/65536", 0x8000) == 0.5
    try:
        c.duty_formula("__import__('os')", 1)
    except ValueError:
        return
    raise AssertionError("unsafe formula accepted")


def test_reset_when():
    held = [(0.0, "0")]
    free = held + [(300.0, "1"), (310.0, "0"), (320.0, "1")]
    assert c.eval_reset_when(free, (0, 250), (260, 400))[0] == "PASS"
    assert c.eval_reset_when(held, (0, 250), (260, 400))[0] == "FAIL"
    assert c.eval_reset_when(free, (290, 400), (0, 250))[0] == "FAIL"


def test_level_and_read():
    ev = [(0.0, "x"), (10.0, "1")]
    assert c.eval_level(ev, (0, 20), 1)[0] == "PASS"
    assert c.eval_level(ev, (0, 20), 0)[0] == "FAIL"
    assert c.eval_level(ev, (0, 5), 1)[0] == "FAIL"


def test_loader_reads_row_and_bit_field_expect(tmp_path):
    tsv = tmp_path / "r.tsv"
    bf = json.dumps([{"bit": 4, "name": "X", "expect": [{"kind": "level", "pad": 4}]}])
    ex = json.dumps([{"kind": "pwm_duty", "pad": 3}])
    tsv.write_text("# c\nbank\taddress\tname\tdescription\tbit_fields\tdirection\twidth\t"
                   "byte_order\tframe\tfw_writers\tformula\tv07_evidence\tstatus\tgaps\texpect\n"
                   f"WRITE\t0x0e\tT\td\t{bf}\tW\t1\t\t\t\t\t\t\t\t\n"
                   f"WRITE\t0x0a\tV\td\t[]\tW\t2 (0x0a,0x0b)\t\t\t\t\t\t\t\t{ex}\n")
    items = c.load_expectations(tsv)
    assert [(i["base"], i["bits"], i["expect"]["kind"], i["width"]) for i in items] == [
        (0x0e, [4], "level", 1), (0x0a, None, "pwm_duty", 2)]


def test_efb_port_faults():
    rtl = "    EFB #(\n .A(1)\n    ) efb_inst (\n        .SPISCSN(a),\n        .WBCLKI(b)\n    );"
    f = dict(c.efb_port_faults(rtl, ["b"]))
    assert f["WBCLKI"].startswith("connected to undriven")
    assert "SPISCKI" in f and "SPISCSN" not in f
