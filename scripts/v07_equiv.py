#!/usr/bin/env python3.15t
"""V07 lift -> regenerate -> lift again: formal + co-sim equivalence of the two lifted netlists (#135).

    python3.15t scripts/v07_equiv.py --board /abs/path/boards/aw2-2d82auto [--skip-lift] [--stages lift,cut,formal,cosim]

  A  = lift of the vendor bitstream (board_loop.py --label V07 --rebuild --prim)
  B  = lift of the Diamond rebuild of A's primitive netlist (board_loop.py --label V07RT on a temp board)
  cut     hard IP (EFB, PLL, EBR, BB) is cut out of both netlists and matched by parameters (placement differs);
          input pins become miter outputs, output pins shared free inputs.  CCU2D/DPR16X4C/ODDRXE modelled in-line.
  formal  yosys miter + clk2fflogic (every clock a free input) -> AIGER -> ABC scorr (registers matched by
          function, not name) + pdr.  Negative controls (mutated B) must be detected.
  cosim   iverilog, A and B side by side with the vendor models, same random pad stimulus + SPI scenario;
          every output pad and every hard-cell input pin compared each 1 ns; first divergence per signal.
          --control {efb_swap,pad_invert}: mutated-B negative control.
Work dir tmp/v07_equiv/ ; log tmp/logs/v07_equiv.log ; result tmp/v07_equiv/result.json (merged per stage).
"""
import argparse
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
PY = os.environ.get("PLURIBUS_PYTHON", "python3.15t")
WORK = REPO / "tmp" / "v07_equiv"
BLAB = "V07RT"           # board_loop label of lift B
RT_DIR = "V07_prim"      # tmp/rt/<dir> holding the Diamond rebuild that B is lifted from
LOG = REPO / "tmp" / "logs" / "v07_equiv.log"
log = logging.getLogger("v07_equiv")

CUT_TYPES = ("EFB", "EHXPLLJ", "DP8KC", "PDPW8KC", "BB")
MODEL_TYPES = ("CCU2D", "DPR16X4C", "ODDRXE")

# Stall guard (60 s without output = hung) is the primary one; overall limits are the backstop
# at 3x the measured cold worst case (logged each run as "took").
YOSYS_OVERALL_S = 600
ABC_OVERALL_S = 1000   # pdr -T 900 + scorr/yosys setup; 3x the measured 275 s to counterexample

# --------------------------------------------------------------------------- behavioural models
MODELS = r"""
module CCU2D #(parameter [15:0] INIT0 = 16'h0000, parameter [15:0] INIT1 = 16'h0000,
    parameter INJECT1_0 = "YES", parameter INJECT1_1 = "YES") (
    input wire CIN, input wire A0, input wire B0, input wire C0, input wire D0,
    input wire A1, input wire B1, input wire C1, input wire D1,
    output wire S0, output wire S1, output wire COUT);
    // vendor CCU2D.v: LUT4 (INIT) = propagate, carry generate = INJECT ? 1 : ~LUT2 (INIT[15:12] term)
    wire [3:0] i0 = {D0, C0, B0, A0};
    wire [3:0] i1 = {D1, C1, B1, A1};
    wire prop_0 = INIT0[i0];
    wire prop_1 = INIT1[i1];
    wire gen_0 = (INJECT1_0 == "YES") ? 1'b1 : ~(INIT0[{2'b11, B0, A0}] );
    wire gen_1 = (INJECT1_1 == "YES") ? 1'b1 : ~(INIT1[{2'b11, B1, A1}] );
    wire gi_0 = (INJECT1_0 == "YES") ? 1'b0 : 1'b1;
    wire gi_1 = (INJECT1_1 == "YES") ? 1'b0 : 1'b1;
    wire cout_0 = (~prop_0 & gen_0) | (prop_0 & CIN);
    wire cout_1 = (~prop_1 & gen_1) | (prop_1 & cout_0);
    assign S0 = prop_0 ^ (CIN & gi_0);
    assign S1 = prop_1 ^ (cout_0 & gi_1);
    assign COUT = cout_1;
endmodule

module DPR16X4C #(parameter initval = "0x0000000000000000") (
    input wire DI3, input wire DI2, input wire DI1, input wire DI0,
    input wire WAD3, input wire WAD2, input wire WAD1, input wire WAD0,
    input wire WRE, input wire WCK,
    input wire RAD3, input wire RAD2, input wire RAD1, input wire RAD0,
    output wire DO3, output wire DO2, output wire DO1, output wire DO0);
    // vendor DPR16X4C.v: write on WCK posedge (zero initval asserted by v07_equiv.py), asynchronous read
    reg [3:0] mem [0:15];
    integer i;
    initial for (i = 0; i < 16; i = i + 1) mem[i] = 4'b0;
    always @(posedge WCK) if (WRE) mem[{WAD3, WAD2, WAD1, WAD0}] <= {DI3, DI2, DI1, DI0};
    wire [3:0] d = mem[{RAD3, RAD2, RAD1, RAD0}];
    assign {DO3, DO2, DO1, DO0} = d;
endmodule

module ODDRXE #(parameter GSR = "ENABLED") (input wire D0, input wire D1, input wire RST, input wire SCLK,
    output wire Q);
    // vendor ODDRXE.v: QP0/QN0 sampled on SCLK rise, QN1 <= QN0 on SCLK fall, Q = SCLK ? QP0 : QN1
    reg qp0 = 1'b0, qn0 = 1'b0, qn1 = 1'b0;
    always @(posedge SCLK or posedge RST) if (RST) begin qp0 <= 1'b0; qn0 <= 1'b0; end
        else begin qp0 <= D0; qn0 <= D1; end
    always @(negedge SCLK or posedge RST) if (RST) qn1 <= 1'b0; else qn1 <= qn0;
    assign Q = SCLK ? qp0 : qn1;
endmodule
"""


# --------------------------------------------------------------------------- verilog text helpers

def _strip_comments(s):
    return re.sub(r"//[^\n]*", "", s)


def _match(s, i, o="(", c=")"):
    """Index of the bracket closing the one opened at s[i]."""
    d = 0
    for j in range(i, len(s)):
        if s[j] == o:
            d += 1
        elif s[j] == c:
            d -= 1
            if d == 0:
                return j
    raise ValueError("unbalanced")


def stub_dirs(src):
    """{type: {port: direction}} from the (* blackbox *) stub modules in the lift."""
    out = {}
    for m in re.finditer(r"\(\*\s*blackbox\s*\*\)\s*module\s+(\w+)\b(.*?)\bendmodule", src, re.S):
        body = m.group(2)
        body = re.sub(r"#\(.*?\)\s*\(", "(", body, count=1, flags=re.S) if "#(" in body[:5] else body
        ports = {}
        for d, name in re.findall(r"\b(input|output|inout)\s+(?:wire\s+)?(?:\[[^\]]+\]\s*)?(\w+)", body):
            ports[name] = d
        out[m.group(1)] = ports
    return out


def find_instances(src, types):
    """[(type, name, params_text, {port: expr}, span)] for module-level instances of `types`."""
    res = []
    for m in re.finditer(r"^    (%s) (?:#\()?" % "|".join(types), src, re.M):
        typ, i = m.group(1), m.end() - 1
        if src[i] == "(":                                    # '#(' params
            pe = _match(src, i)
            params = src[i + 1:pe]
            j = pe + 1
        else:
            params, j = "", m.end() - 1
        mm = re.match(r"\s*(\w+)\s*\(", src[j:])
        if not mm:
            continue
        name = mm.group(1)
        po = j + mm.end() - 1
        pc = _match(src, po)
        conn_txt = _strip_comments(src[po + 1:pc])
        conns, k, d = {}, 0, 0
        for cm in re.finditer(r"\.(\w+)\s*\(", conn_txt):
            if cm.start() < k:
                continue
            ce = _match(conn_txt, cm.end() - 1)
            conns[cm.group(1)] = conn_txt[cm.end():ce].strip()
            k = ce
        end = src.index(";", pc) + 1
        res.append((typ, name, params, conns, (m.start(), end)))
    return res


def key_of(typ, name, params, conns):
    """Placement-independent identity of a hard cell: type + parameters (EBR init, EFB/PLL config) or pad."""
    if typ == "BB":
        return "BB_" + conns.get("B", name)
    p = re.sub(r"\s+", " ", _strip_comments(params)).strip()
    return f"{typ}_{hashlib.md5(p.encode()).hexdigest()[:8]}"


def cut(src, label):
    """Cut every CUT_TYPES instance out of the lift; drop stubs; add models.

    Returns (verilog, info) where info = {key: {"type", "name", "conns": {port: expr}}}.
    Hard-cell inputs become output ports `bb_<key>_<PORT>` of the top module, hard-cell outputs become
    shared input ports of the same name, so A and B meet at identical interfaces.
    """
    dirs = stub_dirs(src)
    insts = find_instances(src, CUT_TYPES)
    info, assigns, ports = {}, [], []
    for typ, name, params, conns, _span in insts:
        key = key_of(typ, name, params, conns)
        if key in info:
            raise SystemExit(f"{label}: two hard cells share key {key} ({info[key]['name']}, {name}); "
                             "cannot match by parameters")
        info[key] = {"type": typ, "name": name, "conns": conns}
        for port, d in dirs[typ].items():
            if typ == "BB" and port == "B":
                continue
            pn = f"bb_{key}_{port}"
            expr = conns.get(port)
            if d == "input":
                ports.append(f"    output wire {pn}")
                assigns.append(f"    assign {pn} = {expr if expr else chr(49) + chr(39) + 'b0'};")
            elif d == "output":
                ports.append(f"    input  wire {pn}")
                if expr:
                    assigns.append(f"    assign {expr} = {pn};")
    out = src
    # tri-state pads: `assign P = en ? v : 1'bz` -> pad value is the external drive when released; the external
    # value is a shared input port and the output enable an extra compared output
    def _ts(m):
        ports.append(f"    output wire oe_{m.group(1)}")
        ports.append(f"    input  wire ext_{m.group(1)}")
        return (f"    assign {m.group(1)} = {m.group(2)} ? {m.group(3)} : ext_{m.group(1)};\n"
                f"    assign oe_{m.group(1)} = {m.group(2)};")
    out = re.sub(r"^    assign (\w+) = (~?\w+(?:\[\d+\])?) \? ([^:;]+?) : 1'bz;[^\n]*", _ts, out, flags=re.M)
    for _t, _n, _p, _c, (a, b) in sorted(insts, key=lambda x: -x[4][0]):
        out = out[:a] + out[b:]
    # drop every blackbox stub + the EFB behavioural template: models/removed instances replace them
    out = re.sub(r"(?://[^\n]*\n)*\(\*\s*blackbox\s*\*\)\s*module\s+\w+\b.*?\bendmodule\s*\n", "", out, flags=re.S)
    out = re.sub(r"module efb_spi_slave \(.*?\n\s*endmodule\s*\n", "", out, flags=re.S)
    m = re.search(r"^module aw2 \(\n", out, re.M)
    out = out[:m.end()] + ",\n".join(ports) + ",\n" + out[m.end():]
    ep = out.index("endmodule", m.start())
    out = out[:ep] + "\n".join(assigns) + "\n" + out[ep:]
    return out + "\n" + MODELS, info


def asserts_zero_init(src):
    """DPR16X4C models assume zero initval (the vendor model's default); fail loud otherwise."""
    bad = {v for v in re.findall(r'DPR16X4C #\(\.initval\("([^"]*)"\)', src) if int(v, 16) != 0}
    if bad:
        raise SystemExit(f"DPR16X4C with non-zero initval {sorted(bad)}: model needs extending")


# --------------------------------------------------------------------------- run helpers

def run(cmd, what, overall_s, cwd=REPO, env=None, logfile=None, stall_s=60):
    """Run with stall guard (no output growth for stall_s) + overall backstop; returns (rc, text)."""
    t0 = time.monotonic()
    logfile = logfile or (WORK / f"{what.replace(' ', '_')}.out")
    with open(logfile, "wb") as fh:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT)
        last, last_t = -1, t0
        while p.poll() is None:
            time.sleep(2)
            sz = os.path.getsize(logfile)
            now = time.monotonic()
            if sz != last:
                last, last_t = sz, now
            elif now - last_t > stall_s:
                p.kill()
                log.error("%s: stalled, no output for %d s (elapsed %.0f s); killed. last line: %s", what,
                          stall_s, now - t0, Path(logfile).read_text(errors="replace").strip().splitlines()[-1:])
                return 124, Path(logfile).read_text(errors="replace")
            if now - t0 > overall_s:
                p.kill()
                log.error("%s: exceeded overall limit %d s; killed", what, overall_s)
                return 124, Path(logfile).read_text(errors="replace")
    log.info("%s: rc=%d in %.1f s", what, p.returncode, time.monotonic() - t0)
    return p.returncode, Path(logfile).read_text(errors="replace")


# --------------------------------------------------------------------------- stages

def _board_path(board, rel):
    """Resolve a board.toml relative path; in a worktree the ../.. hops miss out-of-tree links, so retry from the main checkout."""
    p = (board / rel).resolve()
    if p.exists():
        return p
    common = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True).stdout.strip()
    alt = (Path(common).parent / board.resolve().relative_to(REPO) / rel).resolve()
    return alt if alt.exists() else p


def stage_lift(a, res):
    base = WORK / "board"
    base.mkdir(parents=True, exist_ok=True)
    board = Path(a.board).resolve()
    shutil.copyfile(board / "verilog_header.txt", base / "verilog_header.txt")
    s = s_toml = (board / "board.toml").read_text()
    s = re.sub(r'^((?:pins_tsv|nets_tsv|spi_registers)\s*=\s*)"([^"]+)"',
               lambda m: f'{m.group(1)}"{_board_path(board, m.group(2))}"', s, flags=re.M)
    s += f'\n[bitstreams.{BLAB}]\nbin    = "{WORK}/{BLAB}.bit"\nconfig = "{WORK}/{BLAB}.bit.config"\n'
    (base / "board.toml").write_text(s)
    env = dict(os.environ, PLURIBUS_REPO=str(REPO))
    if not a.skip_lift:
        rc, _ = run([PY, "scripts/board_loop.py", "--board", str(board), "--label", "V07", "--rebuild", "--prim"],
                    "lift A + rebuild", 1800, env=env, stall_s=900)   # board_loop logs to tmp/logs/board_loop_*.log, quiet on stdout
        if rc:
            raise SystemExit("lift/rebuild of V07 failed; tmp/logs/board_loop_V07.log")
        if RT_DIR != "V07_prim":
            # keep-const rebuild (#135): same prim netlist, const ties visible to Diamond; separate work dir,
            # so the board_loop --prim metric build in tmp/rt/V07_prim is not touched.  aw2_roundtrip takes
            # the heavy lock itself (heavy_guard.heavy_lock) and waits for it.
            cfg = str((board / tomllib.loads(s_toml)["bitstreams"]["V07"]["config"]).resolve())
            renv = dict(env, PLURIBUS_VENDOR_KEEP_CONST="1", PLURIBUS_DB_BACKEND="sqlite",
                        PLURIBUS_SQLITE_PATH=str(REPO / "tmp" / "board_loop" / "V07" / "pluribus.db"))
            rc, _ = run([PY, "scripts/aw2_roundtrip.py", "--board", str(board), "--label", "V07", "--config", cfg,
                         "--prim", "--work", RT_DIR], "keepconst rebuild", 3600, env=renv, stall_s=900)
            if rc:
                raise SystemExit(f"keep-const rebuild failed; tmp/logs/ and tmp/rt/{RT_DIR}/diamond.log")
        bit = REPO / "tmp" / "rt" / RT_DIR / "impl1" / "fuzz_impl1.bit"
        shutil.copyfile(bit, WORK / f"{BLAB}.bit")
        rc, _ = run([PY, "scripts/board_loop.py", "--board", str(base), "--label", BLAB], "lift B", 900, env=env, stall_s=600)
        if rc:
            raise SystemExit("lift of V07RT failed; tmp/logs/board_loop_" + BLAB + ".log")
    for lab in ("V07", BLAB):
        if not (REPO / "tmp" / "board_loop" / lab / f"{lab}.v").exists():
            raise SystemExit(f"missing tmp/board_loop/{lab}/{lab}.v (run without --skip-lift)")
    summ = json.loads((REPO / "tmp/board_loop/V07/summary.json").read_text())
    res["rebuild"] = summ.get("rebuild", {}).get("stages", {}).get("compare", {}).get("headline")
    log.info("A and B lifted; rebuild compare: %s", res["rebuild"])


def stage_cut(res):
    infos = {}
    for lab in ("V07", BLAB):
        src = (REPO / "tmp" / "board_loop" / lab / f"{lab}.v").read_text()
        asserts_zero_init(src)
        v, info = cut(src, lab)
        (WORK / f"{lab}_cut.v").write_text(v)
        infos[lab] = info
    ka, kb = set(infos["V07"]), set(infos[BLAB])
    res["hard_cells"] = {"A": len(ka), "B": len(kb), "only_A": sorted(ka - kb), "only_B": sorted(kb - ka)}
    diffs = []
    for k in sorted(ka & kb):
        ca, cb = infos["V07"][k]["conns"], infos[BLAB][k]["conns"]
        if set(ca) != set(cb):
            diffs.append((k, "connected port set differs", sorted(set(ca) ^ set(cb))))
        if k.startswith("BB_") and ca.get("B") != cb.get("B"):
            diffs.append((k, "pad differs", ca.get("B"), cb.get("B")))
    res["hard_cell_port_set_diffs"] = diffs
    log.info("hard cells matched by params: %d common, only-A %s, only-B %s, port-set diffs %s",
             len(ka & kb), sorted(ka - kb), sorted(kb - ka), diffs)
    res["hard_cell_names"] = {k: [infos["V07"][k]["name"], infos[BLAB][k]["name"]]
                              for k in sorted(ka & kb)}


YS_LOAD = """
read_verilog -sv {a}
hierarchy -top aw2
proc; flatten; opt_clean
rename aw2 gold
design -stash gold_d
read_verilog -sv {b}
hierarchy -top aw2
proc; flatten; opt_clean
rename aw2 gate
design -stash gate_d
design -reset
design -copy-from gold_d -as gold gold
design -copy-from gate_d -as gate gate
miter -equiv -flatten {flags} gold gate miter
hierarchy -top miter
memory_map
clk2fflogic
opt -fast
techmap
opt -fast
setundef -zero
aigmap
opt_clean
tee -o {out}.stat stat
write_aiger -zinit -map {out}.map {out}.aig
"""
# scorr = sequential signal-correspondence reduction (registers matched by function, not name); dprove then
# closes the reduced miter.  Output "UNSATISFIABLE" = no input sequence from the init state distinguishes A, B.
PDR_T_S = 900          # pdr TimeMax: 3x the measured 275 s to a counterexample on the first run
ABC_PROVE = "read_aiger {aig}\nprint_stats\nscorr -v\nprint_stats\nwrite_aiger {red}\npdr -v -T %d\n" % PDR_T_S


def yosys_miter(a_v, b_v, out, flags, what):
    ys = WORK / f"{out}.ys"
    ys.write_text(YS_LOAD.format(a=a_v, b=b_v, out=WORK / out, flags=flags))
    rc, _ = run(["yosys", "-q", "-l", str(WORK / f"{out}_yosys.log"), str(ys)], what, YOSYS_OVERALL_S)
    if rc:
        raise SystemExit(f"{what} failed; {WORK}/{out}_yosys.log")
    return WORK / f"{out}.aig"


def abc_run(script, what, overall_s=ABC_OVERALL_S):
    """Run an ABC script via yosys' embedded ABC (no standalone binary).  Returns the ABC log text."""
    (WORK / f"{what}.abc").write_text(script)
    rc, _ = run(["yosys", "-q", "-l", str(WORK / f"{what}.log"), "-p",
                 f"read_verilog {WORK / 'tiny.v'}; synth -top t; abc -script {WORK / (what + '.abc')}"],
                what, overall_s, stall_s=overall_s)   # ABC stdout is block-buffered via yosys: no incremental output, so the overall limit is the guard
    txt = (WORK / f"{what}.log").read_text(errors="replace")
    if rc == 124:
        raise SystemExit(f"{what}: killed (see log)")
    return txt


def proved(txt):
    """('UNSAT' | 'SAT' | '?') of the last ABC verdict."""
    v = re.findall(r"ABC: (UNSATISFIABLE|SATISFIABLE|Networks are equivalent|Networks are NOT equivalent|"
                   r"Property proved|Property DISPROVED|Output \d+ of miter \S+ was asserted in frame \d+)", txt)
    if not v:
        return "?"
    return "UNSAT" if v[-1] in ("UNSATISFIABLE", "Networks are equivalent", "Property proved") else "SAT"


def prove(a_v, b_v, tag):
    aig = yosys_miter(a_v, b_v, f"miter_{tag}", "", f"yosys miter {tag}")
    stat = (WORK / f"miter_{tag}.stat").read_text()
    red = WORK / f"miter_{tag}_red.aig"
    t = abc_run(ABC_PROVE.format(aig=aig, red=red), f"abc_{tag}")
    lat = re.findall(r"(?:Latch|lat) = *(\d+)", t)
    verdict = proved(t)
    # scorr can reduce the miter to a constant output; PDR then prints UNDECIDED on the empty network.
    if verdict == "?" and red.exists():
        lits = aiger_outputs(red)
        verdict = "UNSAT" if lits and all(x == 0 for x in lits) else ("SAT" if lits and all(x == 1 for x in lits) else "?")
    return verdict, {"latches_before": int(lat[0]) if lat else None,
                       "latches_after_scorr": int(lat[1]) if len(lat) > 1 else None}


def aiger_outputs(path):
    """Output literals of a binary AIGER file (header, L latch lines, O output lines are ASCII)."""
    b = Path(path).read_bytes()
    hdr, rest = b.split(b"\n", 1)
    _m, _i, nl, no = (int(x) for x in hdr.split()[1:5])
    return [int(x.split()[0]) for x in rest.split(b"\n", nl + no)[nl:nl + no]]


def attribute(a_v, b_v):
    """Per-output verdict: miter with one cmp_<port> output per top-level output, signal-correspondence reduced.
    An output whose equality literal stays non-constant after scorr is NOT proved equal (suspect)."""
    aig = yosys_miter(a_v, b_v, "attr", "-make_outcmp", "yosys miter attr")
    abc_run(f"read_aiger {aig}\nscorr\nwrite_aiger {WORK / 'attr_red.aig'}\n", "abc_attr")
    names = {}
    for ln in (WORK / "attr.map").read_text().splitlines():
        p = ln.split()
        if p[0] == "output":
            names[int(p[1])] = p[3]
    return sorted(names.get(i, f"out{i}") for i, lit in enumerate(aiger_outputs(WORK / "attr_red.aig"))
                  if lit != 1 and names.get(i) != "trigger")


def mutate(src, kind):
    """Negative controls: a one-bit change B must be flagged by the proof."""
    if kind == "ccu2_init":
        m = re.search(r"CCU2D #\(\.INIT0\(16'b(\d{15})(\d)\)", src)
        return src[:m.start(2)] + ("1" if m.group(2) == "0" else "0") + src[m.end(2):]
    if kind == "efb_wire_swap":
        a = re.search(r"(assign bb_EFB_\w+_WBADRI0 = )([^;]*);", src)
        b = re.search(r"(assign bb_EFB_\w+_WBADRI1 = )([^;]*);", src)
        return (src[:a.start()] + a.group(1) + b.group(2) + ";" + src[a.end():b.start()] + b.group(1)
                + a.group(2) + ";" + src[b.end():])
    raise ValueError(kind)


def stage_formal(res, controls=True):
    (WORK / "tiny.v").write_text("module t(input a, output b); assign b = ~a; endmodule\n")
    f = {}
    t0 = time.monotonic()
    ports = len(re.findall(r"^\s+(?:output|input)\s", (WORK / f"{BLAB}_cut.v").read_text().split("endmodule")[0], re.M))
    v, info = prove(WORK / "V07_cut.v", WORK / f"{BLAB}_cut.v", "ab")
    f["verdict"] = "EQUIVALENT" if v == "UNSAT" else ("NOT EQUIVALENT" if v == "SAT" else "UNDECIDED")
    f.update(info, seconds=round(time.monotonic() - t0, 1), top_ports=ports)
    fr = re.findall(r"was asserted in frame (\d+)", (WORK / "abc_ab.log").read_text())
    if fr:
        f["counterexample_frame"] = int(fr[-1])
    log.info("FORMAL A vs B: %s %s", f["verdict"], info)
    if v != "UNSAT":
        f["not_proved_equal_outputs"] = attribute(WORK / "V07_cut.v", WORK / f"{BLAB}_cut.v")
        log.info("outputs not proved equal by signal correspondence: %s", f["not_proved_equal_outputs"])
    if controls:
        base = (WORK / f"{BLAB}_cut.v").read_text()
        for kind in ("ccu2_init", "efb_wire_swap"):
            (WORK / f"{BLAB}_mut_{kind}.v").write_text(mutate(base, kind))
            vv, _ = prove(WORK / "V07_cut.v", WORK / f"{BLAB}_mut_{kind}.v", f"mut_{kind}")
            f.setdefault("negative_controls", {})[kind] = "detected" if vv == "SAT" else f"NOT DETECTED ({vv})"
            log.info("negative control %s: %s", kind, f["negative_controls"][kind])
    res["formal"] = f


# --------------------------------------------------------------------------- co-sim

SPI_HALF_NS = 55        # STM32 SPI1 72 MHz / 8 = 9 MHz (scripts/sim_no_ip.py)
SAMPLE_NS = 1.0         # compare grid: 1/4 of the 250 MHz PLL period (fastest clock); every input change lands between samples
N_RANDOM_US = 60        # pure-random phase: every input pad incl. the SPI pads
SPI_GAP_US = 3          # settle between frames: ~ 3 fabric clocks of the slowest (62.5 MHz) domain x many
RUN_OUT_US = 100        # free run after the last frame
VVP_S_PER_US = 1.0      # measured 0.32 s per simulated us on this host; backstop = 3x
HEADER_RE = re.compile(r"^    (input|output|inout)\s+wire\s+(\w+)", re.M)


def cosim_rtl(lab, top, path=None):
    """Lift -> simulatable module `top` (hard-IP stubs dropped, vendor models via -y), as scripts/sim_no_ip.py.
    `path` overrides the source (e.g. the primitive netlist handed to Diamond)."""
    import sim_no_ip as sim
    rtl = Path(path).read_text() if path else (REPO / "tmp" / "board_loop" / lab / f"{lab}.v").read_text()
    rtl = sim._BLACKBOX_RE.sub("", rtl)
    rtl = sim._TEMPLATE_RE.sub("", rtl)
    rtl = sim._PRIM_STUB_RE.sub("", rtl)
    m = re.search(r"^    wire pll_wb_[^;]*;[^\n]*\n", rtl, re.M)
    if m and m.start() > rtl.find("efb_inst ("):
        rtl = rtl.replace(m.group(0), "", 1)
        i = rtl.rfind("\n    EFB #(", 0, rtl.find("efb_inst ("))
        rtl = rtl[:i + 1] + m.group(0) + rtl[i + 1:]
    rtl, n = re.subn(r"^module aw2 \(", f"module {top} (", rtl, count=1, flags=re.M)
    assert n == 1
    return rtl


def port_list(rtl):
    head = rtl[rtl.index("module aw2_"):]
    head = head[:head.index(");")]
    return HEADER_RE.findall(head)


def scenario(rng):
    """Directed traffic that exercises the datapaths random register writes miss: AWG table upload + DDS run
    (0x50 table, 0x02 AWG enable, 0x18 frequency word, 0x1c/0x1e amplitude/offset), then arm a capture
    (timebase, trigger, 0xc8 0x07) with random ADC data and read the buffer back (0xa4 burst)."""
    W = 0xA8
    f = []
    f.append(("AWG amplitude", [W, 0x1C, 0xFF, 0x0F], SPI_GAP_US))
    f.append(("AWG offset", [W, 0x1E, 0x00, 0x08], SPI_GAP_US))
    tbl = []
    for i in range(512):     # 512 x int16 big-endian, a 12-bit sine plus noise (aw2-spi-registers.tsv CMD_AWG_TABLE)
        v = int(2047 + 1800 * math.sin(2 * math.pi * i / 512)) + rng.randrange(-40, 40)
        tbl += [(v >> 8) & 0xFF, v & 0xFF]
    f.append(("AWG table upload", [0x50, 0x00] + tbl, SPI_GAP_US))
    for w in (0x01000000, 0x03000000, 0x00123456, 0x20000000):
        f.append(("AWG enable", [W, 0x02, 0x40], SPI_GAP_US))
        f.append((f"AWG_FREQ {w:08x}", [W, 0x18] + [(w >> (8 * i)) & 255 for i in range(4)], 25))
    f.append(("timebase mode", [W, 0x0E, 0x01], SPI_GAP_US))
    f.append(("timebase div", [W, 0x0F, 0x02, 0x00, 0x00, 0x00], SPI_GAP_US))
    f.append(("trigger level", [W, 0x06, 0x80, 0x00], SPI_GAP_US))
    f.append(("trigger hyst", [W, 0x03, 0x70, 0x80, 0x90], SPI_GAP_US))
    f.append(("trigger edge", [W, 0x17, 0x01], SPI_GAP_US))
    f.append(("arm capture", [0xC8, 0x07, 0x07], 120))
    f.append(("status", [0xA0, 0x00, 0xA0] + [0xFF] * 4, SPI_GAP_US))
    f.append(("write ptr", [0xA0, 0x01, 0xA0] + [0xFF] * 4, SPI_GAP_US))
    f.append(("burst read", [0xA4, 0x00, 0xA4] + [0xFF] * 300, SPI_GAP_US))
    return f


def dac_scenario(rng, settle_us=2, nrandom=40, table=False, short=False):
    """DAC datapath sweep (no table: DAC = f(offset, amplitude*0)): AWG on, amplitude/offset walking-ones + random
    16-bit words (12-bit values live in [15:4]) so every DAC_D bit toggles many times; then short bursts with
    the frequency word and a small table so the amplitude multiplier path is exercised too."""
    W = 0xA8
    f = []
    if table:       # 512 x int16 BE sine (full scale +-0x7fff, as the firmware writes it: negated), then the DDS runs
        tbl = []
        for i in range(512):
            v = int(-32767 * math.sin(2 * math.pi * i / 512)) & 0xFFFF
            tbl += [v >> 8, v & 0xFF]
        f.append(("AWG table upload", [0x50, 0x00] + tbl, SPI_GAP_US))
    f += [("AWG enable", [W, 0x02, 0x40], settle_us), ("AWG_FREQ", [W, 0x18, 0x00, 0x00, 0x00, 0x10], settle_us)]
    words = [0x0000, 0xFFF0, 0x8000, 0x7FF0, 0xAAA0, 0x5550] + [1 << b for b in range(4, 16)] + \
            [0xFFF0 ^ (1 << b) for b in range(4, 16)] + [rng.randrange(65536) & 0xFFF0 for _ in range(nrandom)]
    if short:
        words = words[:6] + words[18:24] + words[30:36]
    for amp in ((0xFFF0, 0x7FF0, 0x2AA0) if short else (0xFFF0, 0x0000, 0x7FF0)):
        f.append((f"AWG amp {amp:04x}", [W, 0x1C, amp & 255, amp >> 8], settle_us))
        for w in words:
            f.append((f"AWG offset {w:04x} (amp {amp:04x})", [W, 0x1E, w & 255, w >> 8], settle_us))
    for w in words[:(8 if short else 20)]:
        f.append((f"AWG amp {w:04x}", [W, 0x1C, w & 255, w >> 8], settle_us))
    return f


def spi_stim(board_dir, rng, nrand=3):
    """[(label, bytes)] : the board's real SPI traffic (default config, readbacks) + random values on every register."""
    import sim_no_ip as sim
    import efb_boot_gen as g
    from boardpath import resolve_board_path
    cfg = tomllib.loads((Path(board_dir) / "board.toml").read_text())
    frames = [(l, b, SPI_GAP_US) for l, b in sim.spi_script(board_dir)]
    rows = g.read_map(resolve_board_path(board_dir, cfg["files"]["spi_registers"]))
    lead = {"WRITE": 0xA8, "CTRL": 0xC8}
    for bank, addr, name, _d in rows:
        if bank in lead:
            for v in (0x00, 0xFF, 0x55, 0xAA) + tuple(rng.randrange(256) for _ in range(nrand)):
                frames.append((f"{bank} {name} <= {v:02x}", [lead[bank], addr, v], SPI_GAP_US))
            frames.append((f"{bank} {name} burst", [lead[bank], addr] + [rng.randrange(256) for _ in range(3)], SPI_GAP_US))
    for bank, addr, name, _d in rows:
        if bank == "READ":
            frames.append((f"READ {name}", [0xA0, addr, 0xA0] + [0xFF] * 8, SPI_GAP_US))
    # second pass in shuffled order: registers re-written with different neighbours live
    wr = [f for f in frames if f[0].startswith(("WRITE", "CTRL"))]
    rng.shuffle(wr)
    return scenario(rng) + frames + wr[:len(wr) // 2]


def cosim_tb(ports, hard_pairs, frames, seed, fin_mhz, rand_us=N_RANDOM_US, dump=None):
    ins = [n for d, n in ports if d == "input" and n not in ("XTAL_IN",)]
    spi_in = ["FPGA_nCS"]
    spi_io = {"spi_sck": "spi_sck_d", "spi_mosi": "spi_mosi_d"}
    rnd_in = [n for n in ins if n not in spi_in]
    ext_io = [n for d, n in ports if d == "inout" and n not in spi_io]
    cmp_sig = [n for d, n in ports if d in ("output", "inout") and n not in spi_io]
    cmp_sig += [n for n in spi_io]                      # tb-driven: a DUT driving them shows up as a conflict
    L = ["`timescale 1ns/1ps", "module v07_tb;", "    GSR GSR_INST (.GSR(1'b1));", "    PUR PUR_INST (.PUR(1'b1));",
         "    reg XTAL_IN = 1'b0;", f"    always #{500.0 / fin_mhz:.4f} XTAL_IN = ~XTAL_IN;   // PLL reference {fin_mhz:g} MHz",
         f"    integer seed = {seed};", "    reg [7:0] spi_rx;", "    integer spi_i, k;",
         "    reg spi_sck_d = 1'b0, spi_mosi_d = 1'b0, FPGA_nCS = 1'b1;",
         "    reg rnd_adc = 1'b0, rnd_spi = 1'b0;"]
    for n in rnd_in:
        L.append(f"    reg {n} = 1'b0;")
    for n in ext_io:
        L.append(f"    reg ext_{n} = 1'b0;")
    for tag in ("a", "b"):
        for d, n in ports:
            if n == "XTAL_IN" or n in spi_in or n in rnd_in:
                continue
            L.append(f"    wire {tag}_{n};")
    for tag in ("a", "b"):
        for n, drv in spi_io.items():
            L.append(f"    assign {tag}_{n} = {drv};")
        for n in ext_io:     # board-side drive of a released pad: weak, so the FPGA's own drive wins
            L.append(f"    assign (weak1, weak0) {tag}_{n} = ext_{n};")
    for tag in ("a", "b"):
        conns = []
        for d, n in ports:
            if n == "XTAL_IN" or n in spi_in or n in rnd_in:
                conns.append(f".{n}({n})")
            else:
                conns.append(f".{n}({tag}_{n})")
        L.append(f"    aw2_{tag} dut_{tag} ({', '.join(conns)});")
    L.append(f"    localparam K = {len(cmp_sig) + len(hard_pairs)};")
    L.append("    wire [K-1:0] va = {" + ", ".join([f"a_{n}" for n in cmp_sig] + [f"dut_a.{a}" for _n, a, _b in hard_pairs]) + "};")
    L.append("    wire [K-1:0] vb = {" + ", ".join([f"b_{n}" for n in cmp_sig] + [f"dut_b.{b}" for _n, _a, b in hard_pairs]) + "};")
    names = cmp_sig + [n for n, _a, _b in hard_pairs]
    L.append("    // first divergence per signal; index 0 = leftmost name in the concatenation")
    for i, n in enumerate(names):
        L.append(f"    localparam integer I_{i} = {len(names) - 1 - i};")
    L.append("    reg [K-1:0] seen_h = 0, seen_x = 0;\n    integer ndiv_h [0:K-1];\n    integer ndiv_x [0:K-1];\n    integer samples = 0, nbad = 0;")
    L.append("    initial for (k = 0; k < K; k = k + 1) begin ndiv_h[k] = 0; ndiv_x[k] = 0; end")
    L.append("    // H = both sides known (0/1) and different: a real divergence.  X = one side X/Z: 4-state artefact (RAM collisions, uninitialised reads)")
    L.append("    task report(input integer idx, input [255:0] nm, input a, input b);")
    L.append("        begin if ((a === 1'b0 || a === 1'b1) && (b === 1'b0 || b === 1'b1)) begin")
    L.append("            if (!seen_h[idx]) begin seen_h[idx] = 1'b1; $display(\"DIVH t=%0d ns idx=%0d %0s A=%b B=%b\", $rtoi($realtime), idx, nm, a, b); $fflush; end ndiv_h[idx] = ndiv_h[idx] + 1;")
    L.append("        end else begin")
    L.append("            if (!seen_x[idx]) begin seen_x[idx] = 1'b1; $display(\"DIVX t=%0d ns idx=%0d %0s A=%b B=%b\", $rtoi($realtime), idx, nm, a, b); $fflush; end ndiv_x[idx] = ndiv_x[idx] + 1; end end endtask")
    L.append("    reg [K-1:0] va_prev = {K{1'bx}};\n    integer tog [0:K-1];\n    initial for (k = 0; k < K; k = k + 1) tog[k] = 0;")
    L.append(f"    always #{SAMPLE_NS} begin")
    L.append("        samples = samples + 1;")
    L.append("        if (va !== va_prev) begin for (k = 0; k < K; k = k + 1) if (va[k] !== va_prev[k]) tog[k] = tog[k] + 1; va_prev = va; end")
    L.append("        if (va !== vb) begin nbad = nbad + 1;")
    L.append("            for (k = 0; k < K; k = k + 1) if (va[k] !== vb[k]) case (k)")
    for i, n in enumerate(names):
        L.append(f"                {len(names) - 1 - i}: report(k, \"{n}\", va[k], vb[k]);")
    L.append("            endcase end")
    L.append("    end")
    L.append("    // random pad stimulus: every input flips with p=1/4 at random 1..60 ns steps")
    L.append("    task rflip; begin")
    for n in rnd_in + [f"ext_{x}" for x in ext_io]:
        L.append(f"        if (($random(seed) & 3) == 0) {n} = ~{n};")
    L.append("        end endtask")
    L.append("    integer nvec = 0;")
    L.append("    always begin #(1 + ({$random(seed)} % 60));")
    L.append("        if (rnd_adc) begin rflip; nvec = nvec + 1; end")
    L.append("        if (rnd_spi) begin")
    L.append("            if (($random(seed) & 3) == 0) FPGA_nCS = ~FPGA_nCS;")
    L.append("            if (($random(seed) & 1) == 0) spi_sck_d = ~spi_sck_d;")
    L.append("            if (($random(seed) & 1) == 0) spi_mosi_d = ~spi_mosi_d; end")
    L.append("    end")
    L.append(f"    task spi_begin; begin FPGA_nCS = 1'b0; #{SPI_HALF_NS}; end endtask")
    L.append("    task spi_byte(input [7:0] b); begin")
    L.append("        for (spi_i = 7; spi_i >= 0; spi_i = spi_i - 1) begin")
    L.append(f"            spi_mosi_d = b[spi_i]; #{SPI_HALF_NS};")
    L.append(f"            spi_rx[spi_i] = a_spi_miso; spi_sck_d = 1'b1; #{SPI_HALF_NS}; spi_sck_d = 1'b0;")
    L.append("        end end endtask")
    L.append("    task spi_end; begin #1000; FPGA_nCS = 1'b1; spi_mosi_d = 1'b0; #200; end endtask")
    L.append("    integer nframes = 0;")
    L.append("    always #50000 begin $display(\"PROG t=%0d ns frames=%0d bad_samples=%0d\", $rtoi($realtime), nframes, nbad); $fflush; end")
    for tag in ("a", "b"):          # per-CLKOP-cycle register samples (--dump-regs): one text line per rising edge
        exprs = [f"dut_{tag}.{e[1]}" if e[0] == "spec" else f"dut_{tag}.{e[1]}.MEM[{e[2]}][{e[3]}]"
                 for e in (dump or {}).get("A" if tag == "a" else "B", [])]
        if exprs:
            L.append(f"    integer fw_{tag};\n    initial fw_{tag} = $fopen(\"waves_{tag}.txt\");")
            L.append(f"    always @(posedge dut_{tag}.spec_clk_1) $fwrite(fw_{tag}, \"%0d %b\\n\", $rtoi($realtime), {{" + ", ".join(exprs) + "});")
    L.append("    initial begin")
    L.append("        #3000;   // idle, PLL lock, GSR")
    L.append(f"        rnd_adc = 1; rnd_spi = {1 if rand_us else 0}; #{rand_us * 1000};   // phase 1: random everywhere")
    L.append("        rnd_spi = 0; FPGA_nCS = 1'b1; spi_sck_d = 1'b0; spi_mosi_d = 1'b0; #1000;")
    L.append("        // phase 2: real SPI register traffic, ADC pads random throughout")
    for lab, byts, gap in frames:
        L.append("        spi_begin; " + " ".join(f"spi_byte(8'h{b:02x});" for b in byts)
                 + f" spi_end; nframes = nframes + 1; #{gap * 1000};   // {lab}")
    L.append(f"        rnd_adc = 1; #{RUN_OUT_US * 1000};")
    L.append("        $display(\"COSIM samples=%0d vectors=%0d frames=%0d bad_samples=%0d signals=%0d time_ns=%0d\", samples, nvec, nframes, nbad, K, $rtoi($realtime));")
    L.append("        for (k = 0; k < K; k = k + 1) if (ndiv_h[k] != 0 || ndiv_x[k] != 0) $display(\"DIVCOUNT idx=%0d h=%0d x=%0d\", k, ndiv_h[k], ndiv_x[k]);")
    L.append("        for (k = 0; k < K; k = k + 1) $display(\"TOG idx=%0d n=%0d\", k, tog[k]);")
    L.append("        $finish;")
    L.append("    end")
    L.append("endmodule")
    return "\n".join(L) + "\n", names


def stage_cosim(a, res):
    import random
    import toolchain
    import heavy_guard
    board = Path(a.board).resolve()
    top_cfg = tomllib.loads((board / "board.toml").read_text())
    fin = float(top_cfg.get("pll", {}).get("fin_mhz", 25.0))
    ra, rb = cosim_rtl("V07", "aw2_a"), cosim_rtl(BLAB, "aw2_b", a.b_src)
    if a.control:      # negative control: a one-signal change to B must be flagged
        if a.control == "efb_swap":
            m0, m1 = re.search(r"\.WBADRI0\(([^)]*)\)", rb), re.search(r"\.WBADRI1\(([^)]*)\)", rb)
            rb = rb.replace(m0.group(0), ".WBADRI0(@@)").replace(m1.group(0), f".WBADRI1({m0.group(1)})")
            rb = rb.replace(".WBADRI0(@@)", f".WBADRI0({m1.group(1)})")
        else:
            rb = re.sub(r"^    assign U7_DS = (.*);", r"    assign U7_DS = ~\1;", rb, count=1, flags=re.M)
    if a.b_raw:        # post-PAR netlist (ldbanno): used as is, module renamed; hard-cell pins not compared
        rb = re.sub(r"^module aw2 \(", "module aw2_b (", Path(a.b_src).read_text(), count=1, flags=re.M)
        known = set(re.findall(r"parameter\s+(?:\[[^\]]*\]\s*)?(\w+)", (REPO / "scripts/efb_open_model.v").read_text()))
        mtxt = (REPO / "scripts/efb_open_model.v").read_text()
        mports = set(re.findall(r"\b(\w+)\b", " ".join(re.findall(r"(?:input|output)\s+wire\s+([^;\n]*)", mtxt[:mtxt.index(");")]))))
        em = re.search(r"^\s*EFB\s+(\w+)\s*\(", rb, re.M)     # the hard EFB instance (INST10 in ldbanno output)
        iname = em.group(1)
        i0, i1 = em.end(), rb.index(");", em.end())
        inst = re.sub(r"\.(\w+)\(([^()]*)\)\s*,?\s*", lambda m: m.group(0) if m.group(1) in mports else "", rb[i0:i1])
        rb = rb[:i0] + inst.rstrip().rstrip(",") + rb[i1:]
        rb = re.sub(rf"^\s*defparam {iname}\.(\w+)\s*=[^;]*;[^\n]*\n",       # EFB config the open model does not declare
                    lambda m: m.group(0) if m.group(1) in known else "", rb, flags=re.M)
    pa, pb = port_list(ra), (port_list(ra) if a.b_raw else port_list(rb))
    if pa != pb:
        raise SystemExit(f"top-level port lists differ A vs B: {set(pa) ^ set(pb)}")
    (WORK / "A.v").write_text(ra)
    (WORK / "B.v").write_text(rb)
    infos = {}
    dirs = stub_dirs((REPO / "tmp/board_loop/V07/V07.v").read_text())
    for lab in ("V07", BLAB):
        if a.b_raw and lab == BLAB:
            continue
        src = (Path(a.b_src) if (a.b_src and lab == BLAB) else REPO / "tmp/board_loop" / lab / f"{lab}.v").read_text()
        infos[lab] = {key_of(t, n, p, c): (t, n, c) for t, n, p, c, _ in find_instances(src, CUT_TYPES)}
    pairs = []
    for key in ([] if a.b_raw else sorted(infos["V07"])):
        t, na, ca = infos["V07"][key]
        _t, nb, _cb = infos[BLAB][key]
        for port, d in dirs[t].items():
            if d == "input" and port in ca and t in ("EFB", "EHXPLLJ", "DP8KC", "PDPW8KC", "BB") and not (t == "BB" and port == "B"):
                pairs.append((f"{key}.{port}", f"{na}.{port}", f"{nb}.{port}"))
    rng = random.Random(a.seed)
    frames = dac_scenario(rng, table=a.table, short=a.table) if a.scenario == "dac" else spi_stim(board, rng, a.values_per_reg)
    rand_us = 0 if a.scenario == "dac" else N_RANDOM_US
    if a.max_frames:
        frames = frames[:a.max_frames]
    dump = json.loads(Path(a.dump_regs).read_text()) if a.dump_regs else None
    tb, names = cosim_tb(pa, pairs, frames, a.seed, fin, rand_us, dump)
    (WORK / "cosim_tb.v").write_text(tb)
    vlib = Path(toolchain.diamond_root()) / "cae_library" / "simulation" / "verilog" / "machxo2"
    ylibs = ["-y", str(vlib)]
    if a.ebr_x_policy == "zero":
        # EBR port collisions / read-during-write return X in the vendor model (hardware: undefined but 2-state).
        # Patched copies resolve them to 0 identically in A and B, so X pessimism cannot mask or fake a divergence.
        pl = WORK / "vlib"
        pl.mkdir(exist_ok=True)
        for f in ("DP8KC.v", "PDPW8KC.v"):
            (pl / f).write_text(re.sub(r"1'b[xX]", "1'b0", (vlib / f).read_text()))
        ylibs = ["-y", str(pl)] + ylibs
    rc, out = run(["iverilog", "-g2012", *ylibs, "-Y", ".v", *(["-gno-specify"] if a.b_raw else []), "-o", str(WORK / "cosim.vvp"), "-s", "v07_tb",
                   str(WORK / "A.v"), str(WORK / "B.v"), str(REPO / "scripts/efb_open_model.v"), str(WORK / "cosim_tb.v")],
                  "iverilog cosim", 300)
    if rc:
        raise SystemExit("iverilog failed:\n" + out[-3000:])
    total_us = 3 + rand_us + 1 + sum(((len(b) * 16 + 6) * SPI_HALF_NS + 1200) / 1000 + g for _l, b, g in frames) + RUN_OUT_US
    limit = max(30, a.vvp_s_per_us * total_us)
    t0 = time.monotonic()
    rc, out = run(["vvp", str(WORK / "cosim.vvp")], "vvp cosim", limit, cwd=str(WORK), logfile=WORK / "cosim.out", stall_s=120)
    el = time.monotonic() - t0
    if rc == 124:
        raise SystemExit(f"vvp killed after {el:.0f} s (limit {limit:.0f} s = {a.vvp_s_per_us} s/us x {total_us:.0f} us)")
    log.info("vvp finished in %.1f s (limit %.0f s, sim %.0f us)", el, limit, total_us)
    m = re.search(r"COSIM samples=(\d+) vectors=(\d+) frames=(\d+) bad_samples=(\d+) signals=(\d+) time_ns=(\d+)", out)
    if not m:
        raise SystemExit("no COSIM summary line; see tmp/v07_equiv/cosim.out")
    samples, vectors, nfr, bad, nsig, tns = (int(x) for x in m.groups())
    cnt = {int(i): (int(h), int(x)) for i, h, x in re.findall(r"DIVCOUNT idx=(\d+) h=(\d+) x=(\d+)", out)}
    divs = []
    for mm in re.finditer(r"DIV([HX]) t=(\d+) ns idx=(\d+) (\S+) A=(\S) B=(\S)", out):
        kind, t, idx, nm, va, vb = mm.groups()
        h, x = cnt.get(int(idx), (None, None))
        divs.append({"kind": "known-value" if kind == "H" else "X-vs-known", "signal": nm, "first_ns": int(t),
                     "A": va, "B": vb, "mismatching_samples": h if kind == "H" else x})
    hard = [d for d in divs if d["kind"] == "known-value"]
    tog = {int(i): int(n) for i, n in re.findall(r"TOG idx=(\d+) n=(\d+)", out)}
    # idx counts from the right of the concatenation: names[0] is the leftmost = highest index
    toggles = {names[len(names) - 1 - i]: n for i, n in tog.items()}
    still = sorted(k for k, n in toggles.items() if n <= 1)
    res[("cosim_control_" + a.control if a.control else "cosim") + ("" if a.scenario == "full" else "_" + a.scenario) + ("_bsrc" if a.b_src else "")] = {"sim_ns": tns, "samples": samples, "sample_ns": SAMPLE_NS, "random_vectors": vectors,
                    "spi_frames": nfr, "compared_signals": nsig, "bad_samples": bad, "diverging_signals": divs,
                    "known_value_divergences": len(hard),
                    "pll_clkop_cycles_250MHz": tns // 4, "seed": a.seed, "ebr_x_policy": a.ebr_x_policy, "vvp_seconds": round(el, 1),
                    "toggles_A": toggles, "signals_not_toggling": still, "compared": names}
    log.info("COSIM %d samples (%.1f ns grid, %d ns sim), %d random-input vectors, %d SPI frames, %d signals: "
             "%d bad samples; %d known-value divergences, %d X-vs-known", samples, SAMPLE_NS, tns, vectors, nfr, nsig,
             bad, len(hard), len(divs) - len(hard))
    log.info("coverage: %d / %d compared signals toggled more than once in A; not toggling: %s",
             len(toggles) - len(still), len(toggles), still)
    dac = {k: v for k, v in toggles.items() if k.startswith(("DAC_D", "DAC_CLK", "PWM", "FAST", "U7", "U1", "ADC_ENC"))}
    log.info("pad toggle counts (A): %s", dac)
    for d in divs:
        log.info("  DIV[%s] %s first at %d ns A=%s B=%s (%s samples)", d["kind"], d["signal"], d["first_ns"], d["A"],
                 d["B"], d["mismatching_samples"])



# --------------------------------------------------------------------------- register correspondence (scripts/v07_corr.py)

def _yosys_json(v, out):
    ys = WORK / f"{out}.ys"
    ys.write_text(f"read_verilog -sv {v}\nhierarchy -top aw2\nproc; flatten; opt_clean\nmemory_map\nopt -fast\ntechmap\n"
                  f"dffunmap\nopt_expr\nopt_clean\nwrite_json {WORK / (out + '.json')}\n")
    rc, _ = run(["yosys", "-q", "-l", str(WORK / f"{out}_yosys.log"), str(ys)], f"yosys json {out}", YOSYS_OVERALL_S)
    if rc:
        raise SystemExit(f"yosys json {out} failed; {WORK}/{out}_yosys.log")


def _aig_const0(path):
    """True when the single output literal of a binary AIGER file is constant 0 (miter output proved 0)."""
    b = Path(path).read_bytes()
    hdr, rest = b.split(b"\n", 1)
    _m, _i, nl, no = (int(x) for x in hdr.split()[1:5])
    return int(rest.split(b"\n", nl + no)[nl].split()[0]) == 0


def corr_miter_verdict(tag, outs, pdr_s):
    """Merged miter (matched registers shared) for outputs with prefix in `outs`: scorr, then PDR if not constant 0."""
    import v07_corr as vc
    d = WORK / "corr"
    ys = f"read_json {d / (tag + '.json')}\nhierarchy -top aw2\nopt_clean\nclk2fflogic\nopt -fast\ntechmap\nopt -fast\n" \
         f"setundef -zero\naigmap\nopt_clean\nwrite_aiger -zinit -map {d / (tag + '.map')} {d / (tag + '.aig')}\n"
    (d / f"{tag}.ys").write_text(ys)
    rc, _ = run(["yosys", "-q", "-l", str(d / f"{tag}_yosys.log"), str(d / f"{tag}.ys")], f"yosys aig {tag}", YOSYS_OVERALL_S)
    if rc:
        raise SystemExit(f"yosys aig {tag} failed")
    abc_run(f"read_aiger {d / (tag + '.aig')}\nscorr\nwrite_aiger {d / (tag + '_red.aig')}\n", f"abc_scorr_{tag}", 120)    # scorr on the merged miter: seconds
    if _aig_const0(d / f"{tag}_red.aig"):
        return "PROVED (scorr)"
    t = abc_run(f"read_aiger {d / (tag + '.aig')}\nscorr\npdr -v -T {pdr_s}\n", f"abc_pdr_{tag}", int(pdr_s * 1.25) + 60)
    if "Property proved" in t:
        return "PROVED (pdr)"
    m = re.search(r"asserted in frame (\d+)", t)
    return f"DISPROVED frame {m.group(1)}" if m else f"UNDECIDED (pdr {pdr_s} s)"


def stage_corr(a, res):
    """A<->B register correspondence by bisimulation (simulation-signature partition refinement); matched
    pairs are proved by SAT (obligations: D/CLK/EN/SRST of every matched register equal given shared matched
    state); the output equality is then proved on the merged miter where matched registers are one shared copy."""
    import v07_corr as vc
    d = WORK / "corr"
    d.mkdir(exist_ok=True)
    (WORK / "tiny.v").write_text("module t(input a, output b); assign b = ~a; endmodule\n")
    if not (a.skip_json and (WORK / "A.json").exists()):
        _yosys_json(WORK / "V07_cut.v", "A")
        _yosys_json(WORK / (f"{BLAB}_mut.v" if a.control == "corr_ccu2" else f"{BLAB}_cut.v"), "B")
    if a.control == "corr_ccu2":
        pass
    A, B = vc.load(WORK / "A.json"), vc.load(WORK / "B.json")
    cls, regs, side, rounds = vc.analyse(A, B)
    both, matched = vc.matched_classes(cls)
    un = {s: [n for n in regs[s] if cls[s][n] not in matched] for s in "AB"}
    c = {"registers": {s: len(regs[s]) for s in "AB"}, "matched_classes": len(matched), "rounds": rounds + 1,
         "unmatched": {s: len(un[s]) for s in "AB"}}
    for s in "AB":
        vc.write_cut(WORK / f"{s}.json", d / f"{s}_obl.json", s, cls, both, matched, "obl")
        vc.write_cut(WORK / f"{s}.json", d / f"{s}_out.json", s, cls, both, matched, "out")
    (d / "obl.ys").write_text(f"read_json {d / 'A_obl.json'}\nhierarchy -top aw2\nrename aw2 gold\ndesign -stash g\n"
        f"read_json {d / 'B_obl.json'}\nhierarchy -top aw2\nrename aw2 gate\ndesign -stash h\ndesign -reset\n"
        "design -copy-from g -as gold gold\ndesign -copy-from h -as gate gate\n"
        "miter -equiv -flatten -make_assert gold gate miter\nhierarchy -top miter\nopt -fast\n"
        "sat -verify -prove-asserts miter\n")
    rc, out = run(["yosys", "-l", str(d / "obl.log"), str(d / "obl.ys")], "obligations sat", 300, logfile=d / "obl.out")
    c["obligations"] = "ALL MATCHED PAIRS PROVED EQUAL (SAT UNSAT)" if rc == 0 and "SUCCESS" in out else f"FAILED rc={rc}"
    log.info("corr: %s", {k: c[k] for k in ("registers", "matched_classes", "unmatched", "obligations")})
    for n_, lst in (("A", un["A"]), ("B", un["B"])):
        c[f"unmatched_{n_}_names"] = sorted(side[n_]["names"].get(side[n_]["cells"][r]["connections"]["Q"][0], r) for r in lst)
    if rc == 0 and "SUCCESS" in out:
        for tag, outs, skip in (("dac", ["DAC_D"], ()), ("nodac", None, ("DAC_D",))):
            vc.merged_miter(WORK / "A.json", d / "B_out.json", d / f"{tag}.json", cls, both, matched, outs=outs, skip=skip)
            c[f"miter_{tag}"] = corr_miter_verdict(tag, outs, a.pdr_s)
            log.info("corr merged miter %s: %s", tag, c[f"miter_{tag}"])
    res["corr" + (f"_control_{a.control}" if a.control == "corr_ccu2" else "")] = c


def mutate_for_corr():
    src = (WORK / f"{BLAB}_cut.v").read_text()
    (WORK / f"{BLAB}_mut.v").write_text(mutate(src, "ccu2_init"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--skip-lift", action="store_true", help="reuse tmp/board_loop/{V07,V07RT}")
    ap.add_argument("--stages", default="lift,cut,formal,corr,cosim")
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--ebr-x-policy", choices=("vendor", "zero"), default="zero",
                    help="EBR collision X: vendor model as shipped, or patched copies returning 0")
    ap.add_argument("--control", choices=("efb_swap", "pad_invert", "corr_ccu2"), help="cosim negative control (mutates B)")
    ap.add_argument("--no-controls", action="store_true", help="skip the mutated-B negative controls")
    ap.add_argument("--values-per-reg", type=int, default=2, help="random values per register (+ 00 FF 55 AA)")
    ap.add_argument("--scenario", choices=("full", "dac"), default="full",
                    help="full = random + every register + AWG table; dac = amplitude/offset sweep, DAC_D toggle coverage")
    ap.add_argument("--dump-regs", help="json {A:[...],B:[...]} of registers to sample each CLKOP edge into tmp/v07_equiv/waves_{a,b}.txt")
    ap.add_argument("--table", action="store_true", help="dac scenario: upload a full-scale sine table first (+ shorter sweep)")
    ap.add_argument("--pdr-s", type=int, default=300, help="corr stage: PDR time limit per merged miter")
    ap.add_argument("--skip-json", action="store_true", help="corr stage: reuse tmp/v07_equiv/{A,B}.json")
    ap.add_argument("--b-src", help="cosim: simulate this netlist as B instead of the V07RT lift (e.g. tmp/rt/V07_prim/lifted_prim.v)")
    ap.add_argument("--b-raw", action="store_true", help="--b-src is a post-PAR netlist (ldbanno -n Verilog): no lift preprocessing, pads only")
    ap.add_argument("--keepconst", action="store_true",
                    help="build B from a Diamond rebuild with the const ties visible (PLURIBUS_VENDOR_KEEP_CONST=1); "
                         "own dirs tmp/v07_equiv_keepconst + tmp/rt/V07_prim_keepconst, label V07RTK")
    ap.add_argument("--max-frames", type=int, default=0, help="debug: truncate the SPI frame list")
    ap.add_argument("--vvp-s-per-us", type=float, default=VVP_S_PER_US)
    a = ap.parse_args()
    if a.keepconst:
        global WORK, BLAB, RT_DIR, LOG
        WORK, BLAB, RT_DIR = REPO / "tmp" / "v07_equiv_keepconst", "V07RTK", "V07_prim_keepconst"
        LOG = REPO / "tmp" / "logs" / "v07_equiv_keepconst.log"
    WORK.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG)])
    stages = a.stages.split(",")
    rp = WORK / "result.json"
    res = {}
    if "lift" in stages:
        stage_lift(a, res)
    if "cut" in stages:
        stage_cut(res)
    if "formal" in stages:
        stage_formal(res, controls=not a.no_controls)
    if "corr" in stages:
        if a.control == "corr_ccu2":
            mutate_for_corr()
        stage_corr(a, res)
    if "cosim" in stages:
        stage_cosim(a, res)
    cur = json.loads(rp.read_text()) if rp.exists() else {}      # merge: stages may run in parallel
    cur.update(res)
    rp.write_text(json.dumps(cur, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
