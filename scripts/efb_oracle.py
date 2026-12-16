#!/usr/bin/env python3.15t
"""Diamond oracle for the MachXO2 EFB: config-register payload + input-side routing (#100).

Builds small EFB designs with Diamond (one at a time), then:
  * decodes each bitstream natively and records the `.efb_block` payload, so every
    EFB attribute maps to payload bits by vendor evidence (single-attribute toggles);
  * for `wb_in` (every WISHBONE/SPI input driven by its own flop or pin) runs the
    ncdread/ncd2nmc routing oracle and compares each EFB INPUT pin's net against
    the lifted design (driver flop location).

    python3.15t scripts/efb_oracle.py build [--only NAME ...]
    python3.15t scripts/efb_oracle.py compare
    python3.15t scripts/efb_oracle.py bitdiff [--record]   # --record: twin-identity evidence (PLURIBUS_SQLITE_PATH)

Variant builds corpus/machxo2/twins/efb/<variant>/ (fuzz.v + fuzz.lpf tracked, outputs gitignored; #232) ;
scratch + results tmp/efb_oracle/results.json ;
log tmp/logs/efb_oracle.log.  Diamond is single-seat: heavy_guard lock + RAM gate
before every build.
"""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import toolchain  # noqa: E402
import heavy_guard  # noqa: E402

WORK = REPO / "tmp" / "efb_oracle"
BUILD = REPO / "corpus" / "machxo2" / "twins" / "efb"
LOG = REPO / "tmp" / "logs" / "efb_oracle.log"
STY = REPO / "diamond-fuzz" / "aw21.sty"
DEVICE = "LCMXO2-1200"

# Diamond PAR + Bitgen on a ~25-cell design: measured <= 5 s (one poll tick), 2 builds.
# STALL_S: no growth of diamond.log (primary guard).  OVERALL_S: 6x measured (backstop).
# Expiry: process killed, variant marked failed with last log line + elapsed time.
STALL_S = 30
OVERALL_S = 30
POLL_S = 1     # log-size poll tick; resolves the measured 5 s build

BASE_ATTRS = {
    "EFB_I2C1": "DISABLED", "EFB_I2C2": "DISABLED", "EFB_SPI": "ENABLED",
    "EFB_TC": "DISABLED", "EFB_UFM": "DISABLED", "SPI_MODE": "SLAVE",
    "EFB_WB_CLK_FREQ": "100.0",
}
ALL_ON = {"EFB_I2C1": "ENABLED", "EFB_I2C2": "ENABLED", "EFB_SPI": "ENABLED",
          "EFB_TC": "ENABLED", "EFB_UFM": "ENABLED"}
# one attribute changed per variant, SPI slave side
VARIANTS = {
    "spi_default": {},
    "spi_lsb": {"SPI_LSB_FIRST": "ENABLED"},
    "spi_clkinv": {"SPI_CLK_INV": "ENABLED"},
    "spi_phase": {"SPI_PHASE_ADJ": "ENABLED"},
    "spi_handshake": {"SPI_SLAVE_HANDSHAKE": "ENABLED"},
    "spi_intr_rxrdy": {"SPI_INTR_RXRDY": "ENABLED"},
    "spi_intr_txrdy": {"SPI_INTR_TXRDY": "ENABLED"},
    "spi_intr_rxovr": {"SPI_INTR_RXOVR": "ENABLED"},
    "spi_intr_txovr": {"SPI_INTR_TXOVR": "ENABLED"},
    "spi_wakeup": {"SPI_WAKEUP": "ENABLED"},
    "spi_master": {"SPI_MODE": "MASTER"},
    "spi_master_div": {"SPI_MODE": "MASTER", "SPI_CLK_DIVIDER": "8"},
    "spi_wbclk_50": {"EFB_WB_CLK_FREQ": "50.0"},
    "wb_in": {},          # same attrs as spi_default, flop-driven inputs
    # #109: WB_CLK_FREQ / UFM re-test over the whole .bit, prescaler-bearing peripherals on
    "i2c1_wb100": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED"},
    "i2c1_wb50": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "EFB_WB_CLK_FREQ": "50.0"},
    "tc_wb100": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED"},
    "tc_wb50": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "EFB_WB_CLK_FREQ": "50.0"},
    # #223: I2C / TC attribute -> 0x72 payload, one attribute per build against the enabled-peripheral default
    "i2c1_addr10": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_ADDRESSING": "10BIT",
                    "I2C1_SLAVE_ADDR": "0b1000000001"},
    "i2c1_slave7": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_SLAVE_ADDR": "0b0101001"},
    "i2c1_perf400": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_BUS_PERF": "400kHz"},
    "i2c1_gencall": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_GEN_CALL": "ENABLED"},
    "i2c1_wakeup": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_WAKEUP": "ENABLED"},
    "i2c1_div8": {"EFB_I2C1": "ENABLED", "EFB_SPI": "DISABLED", "I2C1_CLK_DIVIDER": "8"},
    "i2c2_base": {"EFB_I2C2": "ENABLED", "EFB_SPI": "DISABLED"},
    "i2c2_addr10": {"EFB_I2C2": "ENABLED", "EFB_SPI": "DISABLED", "I2C2_ADDRESSING": "10BIT",
                    "I2C2_SLAVE_ADDR": "0b1000000010"},
    "i2c2_slave7": {"EFB_I2C2": "ENABLED", "EFB_SPI": "DISABLED", "I2C2_SLAVE_ADDR": "0b0101010"},
    "i2c2_perf400": {"EFB_I2C2": "ENABLED", "EFB_SPI": "DISABLED", "I2C2_BUS_PERF": "400kHz"},
    "tc_ctcm": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "TC_MODE": "CTCM"},
    "tc_fastpwm": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "TC_MODE": "FASTPWM"},
    "tc_pfcpwm": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "TC_MODE": "PFCPWM"},
    "tc_wdog": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "TC_MODE": "WATCHDOG", "EFB_TC_PORTMODE": "WB"},
    "tc_rstn_off": {"EFB_TC": "ENABLED", "EFB_SPI": "DISABLED", "TC_RESETN": "DISABLED"},
    "all_wb100": dict(ALL_ON),
    "all_wb50": dict(ALL_ON, EFB_WB_CLK_FREQ="50.0"),
    "all_wb12": dict(ALL_ON, EFB_WB_CLK_FREQ="12.5"),
    "all_ufm_off": dict(ALL_ON, EFB_UFM="DISABLED"),
}

EFB_PORTS_TIED = (
    "PLL0DATI7 PLL0DATI6 PLL0DATI5 PLL0DATI4 PLL0DATI3 PLL0DATI2 PLL0DATI1 PLL0DATI0 PLL0ACKI "
    "PLL1DATI7 PLL1DATI6 PLL1DATI5 PLL1DATI4 PLL1DATI3 PLL1DATI2 PLL1DATI1 PLL1DATI0 PLL1ACKI "
    "I2C1SCLI I2C1SDAI I2C2SCLI I2C2SDAI SPISCKI SPIMISOI SPIMOSII TCCLKI TCRSTN TCIC UFMSN"
).split()


def i2c_pins(name):
    """Enabled I2C ports are driven from the dedicated pads (TQFP100: I2C1 SCL 86/SDA 85, I2C2 SCL 84/SDA 83)."""
    a = dict(BASE_ATTRS, **VARIANTS.get(name, {}))
    pads = {}
    if a["EFB_I2C1"] == "ENABLED":
        pads.update(I2C1SCLI=("i2c1_scl", 86), I2C1SDAI=("i2c1_sda", 85))
    if a["EFB_I2C2"] == "ENABLED":
        pads.update(I2C2SCLI=("i2c2_scl", 84), I2C2SDAI=("i2c2_sda", 83))
    return pads


def verilog(name, attrs):
    a = dict(BASE_ATTRS, **attrs)
    params = ",".join(f'.{k}("{v}")' for k, v in a.items())
    pads = i2c_pins(name)
    tied = ",".join(f".{p}({pads[p][0] if p in pads else 'g'})" for p in EFB_PORTS_TIED)
    extra = "".join(f", input wire {n}" for n, _ in pads.values())
    if name == "wb_in":
        # 19 shift-register stages -> one flop per WB input; csn is a pin.
        wb = ("WBCYCI", "WBSTBI", "WBWEI",
              *[f"WBADRI{i}" for i in range(7, -1, -1)],
              *[f"WBDATI{i}" for i in range(7, -1, -1)])
        conns = ",".join(f".{p}(s[{i}])" for i, p in enumerate(wb))
        return f"""module fuzz(input wire clk, input wire d, input wire csn{extra}, output wire out0);
 wire g=1'b0; wire [7:0] o; wire a;
 reg [18:0] s;
 always @(posedge clk) s <= {{s[17:0], d}};
 EFB #({params}) u0 (
  .WBCLKI(clk),.WBRSTI(g),{conns},
  {tied},.SPISCSN(csn),
  .WBDATO7(o[7]),.WBDATO6(o[6]),.WBDATO5(o[5]),.WBDATO4(o[4]),
  .WBDATO3(o[3]),.WBDATO2(o[2]),.WBDATO1(o[1]),.WBDATO0(o[0]),.WBACKO(a));
 reg r; always @(posedge clk) r<=a^(^o); assign out0=r;
endmodule
"""
    wb_g = ",".join(f".{p}(g)" for p in
                    ["WBRSTI", "WBCYCI", "WBSTBI", "WBWEI"]
                    + [f"WBADRI{i}" for i in range(8)]
                    + [f"WBDATI{i}" for i in range(8)])
    return f"""module fuzz(input wire clk{extra}, output wire out0);
 wire g=1'b0; wire [7:0] o; wire a;
 EFB #({params}) u0 (
  .WBCLKI(clk),{wb_g},{tied},.SPISCSN(g),
  .WBDATO7(o[7]),.WBDATO6(o[6]),.WBDATO5(o[5]),.WBDATO4(o[4]),
  .WBDATO3(o[3]),.WBDATO2(o[2]),.WBDATO1(o[1]),.WBDATO0(o[0]),.WBACKO(a));
 reg r; always @(posedge clk) r<=a^(^o); assign out0=r;
endmodule
"""


def lpf(name):
    pads = i2c_pins(name)
    pins = [("clk", 88), ("out0", 98 if "I2C2SCLI" in pads else 84)] + list(pads.values())
    if name == "wb_in":
        pins += [("d", 86), ("csn", 85)]
    body = "BLOCK RESETPATHS;\nBLOCK ASYNCPATHS;\n\n"
    for p, s in pins:
        body += f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;\n\n'
    if VARIANTS.get(name, {}).get("SPI_MODE") == "MASTER":
        body += "SYSCONFIG MASTER_SPI_PORT=ENABLE;\n"
    return body + 'FREQUENCY PORT "clk" 100.000000 MHz;\n'


LDF = """<?xml version="1.0" encoding="UTF-8"?>
<BaliProject version="3.2" title="fuzz" device="LCMXO2-1200HC-5TG100C" default_implementation="impl1">
    <Options/>
    <Implementation title="impl1" dir="impl1" description="impl1" synthesis="lse" default_strategy="Strategy1">
        <Options/>
        <Source name="fuzz.v" type="Verilog" type_short="Verilog"><Options/></Source>
        <Source name="fuzz.lpf" type="Logic Preference" type_short="LPF"><Options/></Source>
    </Implementation>
    <Strategy name="Strategy1" file="%s"/>
</BaliProject>
"""
TCL = ('prj_project open "[file normalize [file join [file dirname [info script]] fuzz.ldf]]"\n'
       "prj_run PAR    -impl impl1\n"
       "prj_run Export -impl impl1 -task Bitgen\n"
       "prj_project close\n")


TCL_MAP_ONLY = ('prj_project open "[file normalize [file join [file dirname [info script]] fuzz.ldf]]"\n'
                "prj_run Synthesis -impl impl1\n"
                "prj_run Translate -impl impl1\n"
                "prj_run Map -impl impl1\n"
                "prj_project close\n")


def setup_logging():
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("efb_oracle")
    if not log.handlers:
        log.setLevel(logging.INFO)
        f = logging.Formatter("%(asctime)s %(message)s")
        for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(LOG)):
            h.setFormatter(f)
            log.addHandler(h)
    return log


def write_target(name):
    d = BUILD / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "design.toml").write_text(f'top = "fuzz"\npurpose = "EFB attribute variant {name} (efb_oracle.py, #232)"\nprofile = "twin"\n')
    attrs = VARIANTS[name]
    (d / "fuzz.v").write_text(verilog(name, attrs))
    (d / "fuzz.lpf").write_text(lpf(name))
    (d / "fuzz.ldf").write_text(LDF % STY)
    (d / "run.tcl").write_text(TCL)
    return d


def diamond_env():
    root = toolchain.diamond_root()
    env = dict(os.environ)
    env["LM_LICENSE_FILE"] = os.environ.get(
        "LM_LICENSE_FILE", os.path.join(root, "license", "license.dat"))
    return os.path.join(root, "bin", "lin64", "diamondc"), env


def mark_vendor_synth(fv):
    """Prefix fuzz.v with `define PLURIBUS_VENDOR_SYNTH (hides verilog.py's sim-only const ties, #208).
    PLURIBUS_VENDOR_KEEP_CONST=1 skips the define so the ties reach Diamond (v07_equiv, #135)."""
    if os.environ.get("PLURIBUS_VENDOR_KEEP_CONST") == "1":
        return
    if fv.exists() and "PLURIBUS_VENDOR_SYNTH" not in fv.read_text()[:200]:
        fv.write_text("`define PLURIBUS_VENDOR_SYNTH\n" + fv.read_text())


def run_diamond(d, log, need_bit=True):
    """diamondc run.tcl in d, as a shared job beside other builds/compares (no-op inside an exclusive batch)."""
    with heavy_guard.shared_lock("diamond_build", log, heavy_guard.JOB_GB["diamond_build"]):
        return _run_diamond(d, log, need_bit)


def _run_diamond(d, log, need_bit=True):
    """diamondc run.tcl in d.  Returns (ok, elapsed_s, detail)."""
    import time
    sys.path.insert(0, str(REPO))
    import dbtools
    dbtools.refuse_worktree_corpus(d)      # outputs are gitignored: a worktree build is lost on cleanup (#235)
    exe, env = diamond_env()
    # Vendor synthesis must see simulation-only constant ties as undriven (verilog.py emit_wires, #208)
    mark_vendor_synth(d / "fuzz.v")
    dlog = d / "diamond.log"
    t0 = time.monotonic()
    with open(dlog, "w") as fh:
        p = subprocess.Popen([exe, "run.tcl"], cwd=str(d), env=env,
                             stdout=fh, stderr=subprocess.STDOUT)
        last_size, last_change = -1, t0
        while p.poll() is None:
            threading.Event().wait(POLL_S)
            now = time.monotonic()
            size = dlog.stat().st_size
            if size != last_size:
                last_size, last_change = size, now
            if now - last_change > STALL_S or now - t0 > OVERALL_S:
                p.kill()
                p.wait()
                tail = dlog.read_text(errors="replace").strip().splitlines()[-1:]
                why = "stall" if now - last_change > STALL_S else "overall limit"
                return False, now - t0, f"killed ({why}); last line: {tail}"
    el = time.monotonic() - t0
    bit = d / "impl1" / "fuzz_impl1.bit"
    if p.returncode != 0 or (need_bit and not bit.exists()):
        errs = [ln for ln in dlog.read_text(errors="replace").splitlines()
                if re.search(r"error|ERROR", ln)][:4]
        return False, el, f"rc={p.returncode} errors={errs}"
    return True, el, "ok"


def efb_payloads(bit):
    import native_config
    text, _pb, _b = native_config.config_from_file(
        str(bit), device=DEVICE, db_root=toolchain.trellis_dbroot())
    blocks = {}
    for m in re.finditer(r"\.efb_block sel 0x([0-9a-f]+) flags 0x[0-9a-f]+ len (\d+)\ndata: ([0-9a-f ]+)",
                         text):
        blocks[int(m.group(1), 16)] = m.group(3).split()
    return text, blocks


def cmd_build(args, log):
    results_p = WORK / "results.json"
    results = json.loads(results_p.read_text()) if results_p.exists() else {}
    for name in (args.only or VARIANTS):
        d = write_target(name)
        if not args.force and (d / "impl1" / "fuzz_impl1.bit").exists() and name in results:
            log.info("%s: already built", name)
            continue
        heavy_guard.wait_available(log, f"diamond {name}")
        ok, el, detail = run_diamond(d, log)
        log.info("build %s: ok=%s took %.1fs %s", name, ok, el, detail)
        rec = {"ok": ok, "seconds": round(el, 1), "detail": detail}
        if ok:
            text, blocks = efb_payloads(d / "impl1" / "fuzz_impl1.bit")
            (d / "decoded.config").write_text(text)
            rec["efb_blocks"] = {hex(k): v for k, v in blocks.items()}
            rec["efb_enable"] = "EFB.ENABLE ENABLED" in text
            log.info("  payload %s", rec["efb_blocks"])
        results[name] = rec
        results_p.write_text(json.dumps(results, indent=1, sort_keys=True))
    return 0


def cmd_report(args, log):
    results = json.loads((WORK / "results.json").read_text())
    base = results.get("spi_default", {}).get("efb_blocks", {}).get("0x54")
    log.info("base payload (spi_default): %s", base)
    for name, rec in sorted(results.items()):
        if not rec["ok"]:
            log.info("%-16s BUILD FAILED  %s", name, rec["detail"][:160])
            continue
        p = rec["efb_blocks"].get("0x54")
        if base and p:
            diff = [(i, base[i], p[i]) for i in range(len(p)) if p[i] != base[i]]
        else:
            diff = None
        log.info("%-16s payload %s  vs base: %s", name, p, diff)
    return 0


def lifted_inputs(log):
    """Lift wb_in's decoded config into a scratch DB; return {oracle pin: driver}.

    driver = ("ff", site, regidx) | ("pad",) | ("none",), from the lifted netlist.
    """
    from sqlalchemy import text
    dbp = WORK / "efbin.db"
    if dbp.exists():
        dbp.unlink()      # derived artifact: rebuild, never migrate
    env = dict(os.environ, PLURIBUS_SQLITE_PATH=str(dbp))
    cfg = BUILD / "wb_in" / "decoded.config"
    pins = WORK / "pins.tsv"
    iodb = json.loads((REPO / "device-db/MachXO2/LCMXO2-1200/iodb.json").read_text())
    pk = iodb["packages"]["TQFP100"]
    rows = "".join(f"{s}\t{pk[s]['row']}\t{pk[s]['col']}\t{pk[s]['pio']}\t{d}\t{lbl}\tefb oracle\t10\t\t\t\t\t\t\n"
                   for s, d, lbl in (("88", "in", "clk"), ("86", "in", "d"),
                                     ("85", "in", "csn"), ("84", "out", "out0")))
    pins.write_text("# device:   LCMXO2-1200\n# package:  TQFP100\n"
                    "# pin row col pio dir label function conf ref chip_pin chip_sig net_in net_out note\n" + rows)
    iom = Path(str(cfg) + ".iomap.tsv")
    if iom.exists():
        iom.unlink()      # fpga_iomap refuses to overwrite
    subprocess.run(["python3.15t", "scripts/fpga_iomap.py", str(cfg)],
                   cwd=str(REPO), env=dict(env, TRELLIS_PACKAGE="TQFP100"), capture_output=True, text=True)
    r = subprocess.run(["python3.15t", "load.py", "--label", "EFBIN", "--config", str(cfg),
                        "--pins", str(pins),
                        "--device", DEVICE, "--package", "TQFP100", "--fuzz"],
                       cwd=str(REPO), env=env, capture_output=True, text=True)
    (WORK / "load.log").write_text(r.stdout + r.stderr)
    if r.returncode != 0:
        raise SystemExit(f"load failed rc={r.returncode}; see {WORK/'load.log'}")
    os.environ["PLURIBUS_SQLITE_PATH"] = str(dbp)
    import db
    out = {}
    with db.engine().connect() as c:
        b = c.execute(text("select id from bitstreams where label='EFBIN'")).scalar()
        for port, net, d in c.execute(text(
                "select port, net, direction from hard_cell_ports "
                "where bitstream=:b and cell='EFB'"), {"b": b}):
            if d != "in":
                continue
            ff = c.execute(text("select cell from ffs where bitstream=:b and q=:n"),
                           {"b": b, "n": net}).fetchall()
            pad = c.execute(text("select pin from pad_map where bitstream=:b and net_in=:n"),
                            {"b": b, "n": net}).fetchall()
            if pad:
                out[port[1:]] = ("pad",)
                continue
            m = re.fullmatch(r"ff_r(\d+)c(\d+)_([A-D])(\d)", ff[0][0]) if ff else None
            out[port[1:]] = (("ff", f"R{m.group(1)}C{m.group(2)}{m.group(3)}", int(m.group(4)))
                             if m else ("none",) if not ff else ("ff?", ff[0][0]))
    return out


def cmd_compare(args, log):
    oj = json.loads((WORK / "oracle" / "wb_in" / "oracle.json").read_text())
    sites = {c["name"]: c["site"] for c in oj["comps"] if c["type"] == "SLICE"}
    want = {}
    for n in oj["nets"]:
        u0 = [p["pin"] for p in n["pins"] if p["comp"] == "u0"]
        for pin in u0:
            drv = [p for p in n["pins"] if p["comp"] != "u0"]
            q = [p for p in drv if p["comp"] in sites and p["pin"] in ("Q0", "Q1")]
            if q:
                want[pin] = ("ff", sites[q[0]["comp"]], int(q[0]["pin"][1]))
            elif any(p["pin"] == "PADDI" for p in drv):
                want[pin] = ("pad",)
            elif any(p["pin"] == "CLK" for p in drv):
                want[pin] = ("clk",)
    got = lifted_inputs(log)
    ins = sorted(k for k in want if k not in ("WBDATO0",))
    ins = [k for k in ins if k in got or re.match(r"WB(ADR|DAT)I|WB(CYC|STB|WE|CLK)I|SPISCSN", k)]
    # Diamond slice sites are one column right of the tile coordinate the lifter uses;
    # require that offset to be the SAME for every flop, else it is not an offset.
    offs = {int(re.match(r"R\d+C(\d+)", want[k][1]).group(1))
            - int(re.match(r"R\d+C(\d+)", got[k][1]).group(1))
            for k in ins if want[k][0] == "ff" and got.get(k, ("",))[0] == "ff"}
    log.info("slice-site column offset oracle - lifter over all flop-driven pins: %s", sorted(offs))
    off = offs.pop() if len(offs) == 1 else 0

    def norm(w):
        if w[0] != "ff":
            return w
        m = re.match(r"R(\d+)C(\d+)(\w)", w[1])
        return ("ff", f"R{m.group(1)}C{int(m.group(2)) - off}{m.group(3)}", w[2])
    ok = miss = wrong = 0
    for k in ins:
        w, g = norm(want[k]), got.get(k)
        if g == w:
            ok += 1
            log.info("MATCH   %-9s %s", k, w)
        elif g is None:
            miss += 1
            log.info("MISSING %-9s oracle %s, lifter has no port", k, w)
        else:
            wrong += 1
            log.info("WRONG   %-9s oracle %s lifter %s", k, w, g)
    extra = sorted(set(got) - set(ins))
    log.info("EFB input pins: matched %d / (matched %d + missing %d + wrong %d + extra %d) ; extra=%s",
             ok, ok, miss, wrong, len(extra), extra)
    return 0


# (a, b, attribute that differs, scorer fields proven absent from the bitstream) pairs for `bitdiff`
BITDIFF_PAIRS = [
    ("spi_default", "spi_wbclk_50", "WB_CLK_FREQ, SPI", ["EFB.EFB_WB_CLK_FREQ"]),
    ("i2c1_wb100", "i2c1_wb50", "WB_CLK_FREQ, I2C1", ["EFB.EFB_WB_CLK_FREQ"]),
    ("tc_wb100", "tc_wb50", "WB_CLK_FREQ, TC", ["EFB.EFB_WB_CLK_FREQ"]),
    ("i2c1_wb100", "i2c1_addr10", "I2C1_ADDRESSING + SLAVE_ADDR (10BIT)", ["EFB.I2C1_ADDRESSING", "EFB.I2C1_SLAVE_ADDR"]),
    ("i2c1_wb100", "i2c1_slave7", "I2C1_SLAVE_ADDR (7 bit)", ["EFB.I2C1_SLAVE_ADDR"]),
    ("i2c1_wb100", "i2c1_perf400", "I2C1_BUS_PERF", ["EFB.I2C1_BUS_PERF"]),
    ("i2c2_base", "i2c2_addr10", "I2C2_ADDRESSING + SLAVE_ADDR (10BIT)", ["EFB.I2C2_ADDRESSING", "EFB.I2C2_SLAVE_ADDR"]),
    ("i2c2_base", "i2c2_slave7", "I2C2_SLAVE_ADDR (7 bit)", ["EFB.I2C2_SLAVE_ADDR"]),
    ("i2c2_base", "i2c2_perf400", "I2C2_BUS_PERF", ["EFB.I2C2_BUS_PERF"]),
    ("all_wb100", "all_wb50", "WB_CLK_FREQ, all peripherals", ["EFB.EFB_WB_CLK_FREQ"]),
    ("all_wb100", "all_wb12", "WB_CLK_FREQ 12.5, all peripherals", ["EFB.EFB_WB_CLK_FREQ"]),
    ("all_wb100", "all_ufm_off", "EFB_UFM, all peripherals", ["EFB.EFB_UFM"]),
]


def cmd_bitdiff(args, log):
    """Byte-compare whole .bit files of attribute-only pairs (header/date bytes reported)."""
    for a, b, what, fields in BITDIFF_PAIRS:
        pa, pb = (BUILD / n / "impl1" / "fuzz_impl1.bit" for n in (a, b))
        if not (pa.exists() and pb.exists()):
            log.info("%-12s vs %-12s [%s]: not built", a, b, what)
            continue
        x, y = pa.read_bytes(), pb.read_bytes()
        d = [i for i in range(min(len(x), len(y))) if x[i] != y[i]]
        log.info("%-12s vs %-12s [%s]: len %d/%d, %d differing bytes at %s",
                 a, b, what, len(x), len(y), len(d), d[:12])
        strip = lambda t: re.sub(rb"Date: [^\0]*\0", b"", t, count=1)
        log.info("    identical once the header Date string is removed: %s", strip(x) == strip(y))
        if args.record:
            import machxo2_twin_common as TC
            res = TC.identity(pa, pb)
            with TC.engine_conn() as conn:
                eid = TC.record_pair(conn, f"{a}|{b}", f"scripts/efb_oracle.py:BITDIFF_PAIRS:{a}|{b}", "scripts/efb_oracle.py",
                                     f"twins/efb/{a}", f"twins/efb/{b}", res, {"pair": "EFB attribute pair", "differs": what, "fields": fields})
            log.info("    evidence %d identical=%s (payload differing bytes %d)", eid, res["identical"], res["n_payload_diff"])
    if args.record:
        import machxo2_twin_common as TC
        TC.rebuild_claims(log.info)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--only", nargs="*")
    b.add_argument("--force", action="store_true")
    sub.add_parser("report")
    sub.add_parser("compare")
    sub.add_parser("bitdiff").add_argument("--record", action="store_true")
    args = ap.parse_args()
    log = setup_logging()
    WORK.mkdir(parents=True, exist_ok=True)
    return {"build": cmd_build, "report": cmd_report, "compare": cmd_compare,
            "bitdiff": cmd_bitdiff}[args.cmd](args, log)


if __name__ == "__main__":
    sys.exit(main())
