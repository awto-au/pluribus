"""pins_audit (#250): per-pin lift-vs-annotation verdicts on a 4-pin fixture; headline arithmetic."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pins_audit as P  # noqa: E402

SCHEMA = """
create table ffs(bitstream, cell, clk, ce, d, q, lsr, dtype, d_fault);
create table luts(bitstream, cell, init, a, b, c, d, e, f, z, deps, fn);
create table cell_names(bitstream, cell, name, description, confidence);
create table hard_cells(bitstream, cell, kind, params);
create table hard_cell_ports(bitstream, cell, port, direction, role, net);
create table net_fanout(bitstream, net, cell_type, cell, pin, out_net);
create table hard_ip(bitstream, name, prim, params, pins, not_lifted);
create table pad_tristate(bitstream, pin, ts_net, tsmux, drv_const);
create table pad_map(bitstream, pin, label, row, col, pio, direction, net_in, net_out, iostd, drive, pull, si_function,
                     conn_class, chip_ref, chip_pin, chip_signal);
insert into ffs values (1,'ff_a',null,null,null,'nq',null,null,null);
insert into cell_names values (1,'ff_a','TIMEBASE_MODE_FAST_CH1','REG WRITE 0x0e TIMEBASE_MODE.FAST_CH1 bit 4','inferred');
insert into pad_map values (1,2,'FAST',3,0,'B','out','nq','pad_2','OUTPUT_LVTTL33','8','FAILSAFE',null,'fabric','?','?','?');
insert into pad_map values (1,3,'ADC',4,21,'A','in','nin','','INPUT_LVTTL33','','UP',null,'fabric','U1','5','D');
insert into net_fanout values (1,'nin','FF','ff_a','D','nq');
insert into hard_ip values (1,'IOL','ODDRXE','x','{"D0":{"net":"c1"},"D1":{"net":"c0"},"SCLK":{"net":"nclk"},"RST":{"net":"c0","inv":false},"Q":{"net":null,"pad_pin":4}}',null);
insert into hard_ip values (1,'PLL','EHXPLLJ','x','{"CLKOS3":{"dir":"out","net":"nclk"},"CLKI":{"dir":"in","net":"nx","pad_pin":1}}',null);
insert into pad_tristate values (1,5,'nq','INV','c0');
"""


def _fx():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    base = dict(pad_site="", bank=3, IO_TYPE="", DRIVE="", PULLMODE="", SLEWRATE="", OPENDRAIN="", HYSTERESIS="", CLAMP="",
                BANK_VCCIO="", role="", label="", direction="", status="unused")
    rows = {1: dict(base, status="used", direction="in", IO_TYPE="INPUT_LVTTL33", PULLMODE="FAILSAFE", pad_site="R2C0:PIOC", role="PLL ref clock"),
            2: dict(base, status="used", direction="out", IO_TYPE="OUTPUT_LVTTL33", DRIVE="8", PULLMODE="FAILSAFE", pad_site="R3C0:PIOB"),
            3: dict(base, status="used", direction="in", IO_TYPE="INPUT_LVTTL33", PULLMODE="UP", pad_site="R4C21:PIOA"),
            4: dict(base, status="used", direction="out", IO_TYPE="OUTPUT_LVTTL33", DRIVE="24", PULLMODE="UP", pad_site="R5C21:PIOA"),
            5: dict(base, status="used", direction="tristate", IO_TYPE="OUTPUT_LVTTL33", PULLMODE="NONE", pad_site="R8C21:PIOA"),
            6: dict(base, pad_site="R9C0:PIOA", PULLMODE="FAILSAFE", DRIVE="8"),
            7: dict(base)}
    dpins = {p: dict(side="left") for p in rows}
    ann = {1: dict(row="2", col="0", pio="C", dir="in", label="XTAL", function="PLL ref", conf="10", chip_ref="X", chip_pin="1", note="", text="PLL ref"),
           2: dict(row="3", col="0", pio="B", dir="out", label="FAST", function="REG 0x0e bit4 (decode)", conf="5", chip_ref="?", chip_pin="?", note="",
                   text="REG 0x0e bit4 (decode)"),
           4: dict(row="5", col="21", pio="A", dir="out", label="ENC", function="output SSTL25_I drive-24 pull=NONE PLL CLKOS", conf="8",
                   chip_ref="U", chip_pin="1", note="", text="output SSTL25_I drive-24 pull=NONE PLL CLKOS"),
           5: dict(row="8", col="21", pio="A", dir="out", label="EN", function="plain out", conf="10", chip_ref="U", chip_pin="2", note="", text="plain out")}
    return c, rows, dpins, ann


def test_audit_verdicts():
    c, rows, dpins, ann = _fx()
    out, h = P.audit(dpins, rows, ann, c, 1)
    by = {r["pin"]: r["res"] for r in out}
    assert len(out) == 7                                           # every package pin gets a row
    assert by[1]["function"]["verdict"] == "match" and by[1]["site"]["verdict"] == "match"
    assert by[2]["reg_ref"]["verdict"] == "match"                  # REG 0x0e bit4 found on the driving FF
    assert by[2]["board_conn"]["verdict"] == "annotation-missing"  # annotation destination '?'
    assert by[3]["presence"]["verdict"] == "extra"                 # lifted used, annotation lacks it
    assert by[3]["IO_TYPE"]["verdict"] == "annotation-missing"
    assert (by[4]["IO_TYPE"]["verdict"], by[4]["PULLMODE"]["verdict"], by[4]["DRIVE"]["verdict"]) == ("mismatch", "mismatch", "match")
    assert by[4]["clock_ref"]["verdict"] == "mismatch"             # annotation CLKOS, lift CLKOS3
    assert by[5]["direction"]["verdict"] == "mismatch"             # annotation plain out, lift tri-state
    assert by[6]["presence"]["verdict"] == "match" and by[6]["direction"]["verdict"] == "n/a"
    assert out[5]["probe"] and "unused pad" in out[5]["probe"][-1]
    assert h["total"]["mismatch"] == 4 and h["total"]["extra"] == 1


def test_headline_fraction():
    h = {v: 0 for v in P.VERDICTS}
    h.update({"match": 3, "mismatch": 1, "annotation-missing": 1, "lift-missing": 1, "extra": 1, "bits-silent": 9, "n/a": 9})
    assert P.frac(h)[:2] == (3, 7)
    assert P.std_of("OUTPUT_LVTTL33") == "LVTTL33" and P.std_of("SSTL25_I") == "SSTL25_I"
