#!/usr/bin/env python3.15t
"""One-knob Diamond pairs behind the forced-MATCH scorer rules (#239): generate, check, record.

    python3.15t scripts/machxo2_rule_pairs.py gen                  # specimen sources -> twins/{pio,jtag}/<name> (worktree + main checkout)
    python3.15t scripts/machxo2_rule_pairs.py check [--record]     # bit identity + decode of each pair; --record writes evidence

Build: python3.15t scripts/machxo2_construct_build.py --dir <main>/corpus/machxo2/twins/pio (and .../jtag).
Pairs: PAIRS below -> twin-identity evidence (pair "rule pair"); provenance/proof_kinds.py derives the rule claims.
Log: tmp/logs/machxo2_rule_pairs.log
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import machxo2_twin_common as TC  # noqa: E402
from machxo2_pio_pair_specimens import bus, lpf  # noqa: E402
from provenance import proof_kinds as PK  # noqa: E402

LOG = REPO / "tmp/logs/machxo2_rule_pairs.log"
OUT_PAD = ("d0", "36")
BIDIR_TOP = """module top (input clk, inout io0, output q0);
reg t, oe, r;
always @(posedge clk) begin t <= ~t; oe <= ~oe; r <= io0; end
assign io0 = oe ? t : 1'bz;
assign q0 = r;
endmodule
"""
JTAG_TOP = """module top (input clk, output out0);
wire gnd = 1'b0;
wire vcc = 1'b1;
wire jce1_w, jshift_w;
JTAGF #(.ER1("ENABLED"), .ER2("DISABLED")) u0 (
    .TCK(), .TMS(), .TDI(), %s,
    .TDO(), .JTCK(), .JTDI(), .JSHIFT(jshift_w), .JUPDATE(), .JRSTN(),
    .JCE1(jce1_w), .JCE2(), .JRTI1(), .JRTI2()
);
reg out0_r;
always @(posedge clk) out0_r <= jce1_w;
assign out0 = out0_r;
endmodule
"""
# bidir OPENDRAIN sweep (#240): name -> IOBUF options besides OPENDRAIN
BIDIR_VARIANTS = {"LVCMOS33_d4": "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=4", "LVCMOS33_d12": "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=12",
                  "LVCMOS33_d16": "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=16", "LVCMOS33_up": "IO_TYPE=LVCMOS33 PULLMODE=UP DRIVE=8",
                  "LVCMOS18_d8": "IO_TYPE=LVCMOS18 PULLMODE=NONE DRIVE=8"}
JTAG_LPF = 'LOCATE COMP "clk" SITE "88";\nIOBUF PORT "clk" IO_TYPE=LVCMOS33;\nLOCATE COMP "out0" SITE "84";\nIOBUF PORT "out0" IO_TYPE=LVCMOS33;\n'
JTAG_VARIANTS = {"jt_tie0": ".JTDO1(gnd), .JTDO2(gnd)", "jt_tie1": ".JTDO1(vcc), .JTDO2(vcc)",
                 "jt_open": ".JTDO1(), .JTDO2()", "jt_jtdo1_1": ".JTDO1(vcc), .JTDO2(gnd)"}


def specimens():
    """{(kind, name): (verilog, lpf text, purpose)}"""
    s = {}
    for t, ds in (("LVCMOS33", ("4", "8", "12")), ("LVCMOS18", ("4", "8", "12"))):
        for d in ds:
            s[("pio", f"od_off_{t}_d{d}")] = (bus(1), lpf([(*OUT_PAD, f"IO_TYPE={t} PULLMODE=NONE DRIVE={d} OPENDRAIN=OFF")]),
                                              f"{t} DRIVE={d} OPENDRAIN=OFF (partner of coverage7/od_{t}_d{d})")
    for od in ("ON", "OFF"):
        s[("pio", f"od_in_{od.lower()}_LVCMOS33")] = (
            bus(1, 1), lpf([(*OUT_PAD, "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=8"), ("i0", "37", f"IO_TYPE=LVCMOS33 PULLMODE=NONE OPENDRAIN={od}"),
                            ("q0", "35", "IO_TYPE=LVCMOS33")]), f"input pad 37 OPENDRAIN={od}")
    for od in ("ON", "OFF"):
        s[("pio", f"od_bi_{od.lower()}_LVCMOS33")] = (
            BIDIR_TOP, lpf([("io0", "36", f"IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=8 OPENDRAIN={od}"), ("q0", "35", "IO_TYPE=LVCMOS33")]),
            f"bidir pad 36 OPENDRAIN={od}")
    for od in ("ON", "OFF"):
        for name, opts in BIDIR_VARIANTS.items():
            s[("pio", f"od_bi_{od.lower()}_{name}")] = (
                BIDIR_TOP, lpf([("io0", "36", f"{opts} OPENDRAIN={od}"), ("q0", "35", "IO_TYPE=" + opts.split()[0].split("=")[1])]),
                f"bidir pad 36 {opts} OPENDRAIN={od} (#240)")
    for n, ports in JTAG_VARIANTS.items():
        s[("jtag", n)] = (JTAG_TOP % ports, JTAG_LPF, f"JTAGF {ports}")
    return s


# rule, field, a, b, what differs (a/b = corpus_builds designs).  Expectation per rule is in provenance/proof_kinds.py RULES.
PAIRS = (
    [("pio-opendrain-off", "PIO.OPENDRAIN", f"coverage7/od_{t}_d{d}", f"twins/pio/od_off_{t}_d{d}", f"{t} DRIVE={d} OPENDRAIN ON vs OFF")
     for t in ("LVCMOS33", "LVCMOS18") for d in ("4", "8", "12")]
    + [("pio-opendrain-off", "PIO.OPENDRAIN", "coverage5/od16_LVCMOS33_d16", "coverage7/od_LVCMOS33_d16_off", "LVCMOS33 DRIVE=16 OPENDRAIN ON vs OFF"),
       ("pio-opendrain-off", "PIO.OPENDRAIN", "twins/pio/od_bi_on_LVCMOS33", "twins/pio/od_bi_off_LVCMOS33", "bidir pad OPENDRAIN ON vs OFF"),
       ("pio-opendrain-input", "PIO.OPENDRAIN", "twins/pio/od_in_on_LVCMOS33", "twins/pio/od_in_off_LVCMOS33", "input pad OPENDRAIN ON vs OFF")]
    + [("pio-opendrain-off", "PIO.OPENDRAIN", f"twins/pio/od_bi_on_{n}", f"twins/pio/od_bi_off_{n}", f"bidir {n} OPENDRAIN ON vs OFF")
       for n in BIDIR_VARIANTS if n in ("LVCMOS33_d4", "LVCMOS33_d12", "LVCMOS33_d16")]    # _up: Diamond drops OD with PULLMODE=UP (bit-identical); LVCMOS18_d8 ON undecoded (1.8 V bank code)
    + [("pio-drive-fixed", "PIO.DRIVE", f"diamond-fuzz/re_iostd_{t}_NONE_d4", f"diamond-fuzz/re_iostd_{t}_NONE_d16", f"{t} LPF DRIVE 4 vs 16")
       for t in ("HSTL18_I", "SSTL18_I", "PCI33")]
    + [("hip-jtag-tie-unrouted", "HIP.JTAG.tie", "twins/jtag/jt_tie0", f"twins/jtag/{b}", f"JTAGF JTDO1/2 tied 0 vs {b}")
       for b in ("jt_tie1", "jt_open", "jt_jtdo1_1")]
)


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def gen():
    for (kind, name), (v, lp, purpose) in specimens().items():
        for root in (REPO, TC.MAIN):
            d = root / "corpus/machxo2/twins" / kind / name
            (d / "src").mkdir(parents=True, exist_ok=True)
            (d / "src/top.v").write_text(v)
            (d / "placement.lpf").write_text(lp)
            TC.write_design_toml(d, f"rule pair specimen: {purpose} (#239)")
        log(f"gen {kind}/{name}")


def bit_of(design):
    """.bit path of a registered corpus_builds design (old fuzz set: diamond-fuzz/targets/<name>/impl1)."""
    for p in (TC.MAIN / "corpus/machxo2" / design / "impl1/fuzz_impl1.bit",
              TC.MAIN / "diamond-fuzz/targets" / design.split("/", 1)[-1] / "impl1/fuzz_impl1.bit"):
        if p.exists():
            return p
    return None


def sites(design, field):
    """[(site, diamond value, our value)] of one scorer field from the build's compare.json."""
    p = TC.MAIN / "corpus/machxo2" / design / "compare.json"
    if not p.exists():
        return []
    return [(s.get("site"), r["diamond"], r["pluribus"]) for s in json.loads(p.read_text())["sites"] for r in s["fields"] if r["field"] == field]


def proves(rule, field, res, da, db_):
    """Does this pair prove the rule?  Mode from provenance/proof_kinds.RULES.
    identical: bits identical and Diamond reports the same value on both builds (the knob changed nothing anywhere).
    encoded: bits differ, Diamond reports ON on a / OFF on b, and our decode reports ON on a / not ON on b (site 36)."""
    mode = PK.RULES[rule][4]
    if mode == "identical":
        return bool(res["identical"] and da and [r[1] for r in da] == [r[1] for r in db_])
    pa = [r for r in da if r[0] == "36"]
    pb = [r for r in db_ if r[0] == "36"]
    return bool(not res["identical"] and pa and pb and pa[0][1:] == ("ON", "ON") and pb[0][1] == "OFF" and pb[0][2] != "ON")


def check(record):
    conn_cm = TC.engine_conn() if record else None
    conn = conn_cm.__enter__() if conn_cm else None
    for rule, field, a, b, what in PAIRS:
        ba, bb = bit_of(a), bit_of(b)
        if not (ba and bb):
            log(f"{rule} {a} vs {b}: missing build ({'a' if not ba else 'b'})")
            continue
        res = TC.identity(ba, bb)
        da, db_ = sites(a, field), sites(b, field)
        ok = proves(rule, field, res, da, db_)
        log(f"{rule} [{what}] {a} vs {b}: identical={res['identical']} payload_diff={res['n_payload_diff']} proves={ok}\n    {a}: {da}\n    {b}: {db_}")
        if conn is not None:
            ev = TC.record_pair(conn, f"{a}|{b}", f"scripts/machxo2_rule_pairs.py:{a}|{b}", "scripts/machxo2_rule_pairs.py", a, b, res,
                                {"pair": PK.RULE_PAIR, "proves": ok, "rule": rule, "field": field, "differs": what,
                                 "decode_a": da, "decode_b": db_})
            log(f"  evidence {ev}")
    if conn_cm:
        conn_cm.__exit__(None, None, None)
        TC.rebuild_claims(log)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("gen", "check"))
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    gen() if a.cmd == "gen" else check(a.record)


if __name__ == "__main__":
    main()
