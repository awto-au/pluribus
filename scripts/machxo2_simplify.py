#!/usr/bin/env python3.15t
"""MachXO2 simplification pass (#245 track 2, plan step B.3): structural lift -> readable RTL, proven equal.

    python3.15t scripts/machxo2_simplify.py --board boards/aw2-2d82auto --label V07 [--raw path/to/V07.v]
        [--no-formal] [--survey path/to/gates.v] [--control] [--names [names.anchored.tsv]]

  in   tmp/board_loop/<label>/<label>.v   (raw structural lift; main checkout is searched if absent here)
  out  tmp/stage/<label>/<label>_rtl.v  (regenerable) + <label>_rtl_report.json
  engine lifters/machxo2_rtl.py  (LUT4 -> minimised expressions, alias collapse, CCU2 -> add/sub/compare/counter,
         FF groups, shift registers; EBR/EFB/PLL/IO/DPRAM/ODDR stay instantiated)
  proof  both netlists go through v07_equiv.cut (hard IP cut to ports, CCU2D/DPR/ODDR modelled), then a yosys
         name-matched equivalence (equiv_make + equiv_simple + equiv_induct).  Registers keep their names, so each
         register D-cone, output pad and hard-IP input pin is one $equiv cell: proven / undecided.
         Output is emitted only if every cell is proven; else transforms are disabled one class at a time and
         the failing cell names are reported.
  --names  apply name_cones anchored names (scripts/rtl_names.py): FF identifiers from sources with confidence != speculative
         (analyst/spi/pads/structure); llm names in the declaration comment only.  The positional output is proven first,
         then the named output is proven against the raw netlist renamed by the same bijection.  Report key `naming`
         holds the FF metric (meaning-bearing / structure / llm / positional).
  --control  mutates one LUT INIT in the simplified netlist; the checker must flag it.
  --survey   stock yosys passes (extract_fa, alumacc, extract_counter, fsm_detect, abc, ...) on raw vs simplified
         cut netlists; what each pass recognises goes to the report.
Log tmp/logs/machxo2_simplify.log.  Work dir tmp/machxo2_simplify/<label>.
"""
import argparse
import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
from lifters import machxo2_rtl as rtl  # noqa: E402

LOG = REPO / "tmp" / "logs" / "machxo2_simplify.log"
log = logging.getLogger("machxo2_simplify")
YOSYS_STALL_S = 60          # no output for 60 s = hung (shared-box rule)
YOSYS_OVERALL_S = 900       # backstop, ~3x measured cold run


def find_raw(label, raw):
    if raw:
        return Path(raw)
    for base in (REPO, *[p for p in REPO.parents if (p / "schema.py").exists()]):
        c = base / "tmp" / "board_loop" / label / f"{label}.v"
        if c.exists():
            return c
    sys.exit(f"raw lift tmp/board_loop/{label}/{label}.v not found; pass --raw")


def run_yosys(script, what, work, stall_s=YOSYS_STALL_S, overall_s=YOSYS_OVERALL_S):
    ys = work / f"{what}.ys"
    ys.write_text(script)
    out = work / f"{what}.out"
    t0 = time.monotonic()
    with open(out, "wb") as fh:
        p = subprocess.Popen(["yosys", "-l", str(work / f"{what}.log"), str(ys)], stdout=fh, stderr=subprocess.STDOUT)
        last, last_t = -1, t0
        while p.poll() is None:
            time.sleep(1)
            sz = out.stat().st_size
            now = time.monotonic()
            if sz != last:
                last, last_t = sz, now
            elif now - last_t > stall_s or now - t0 > overall_s:
                p.kill()
                log.error("%s: killed (silence %.0f s, elapsed %.0f s); last line: %s", what, now - last_t, now - t0,
                          out.read_text(errors="replace").strip().splitlines()[-1:])
                return 124, out.read_text(errors="replace")
    log.info("%s: rc=%d in %.1f s", what, p.returncode, time.monotonic() - t0)
    return p.returncode, out.read_text(errors="replace")


EQUIV_YS = """
read_verilog -sv {gold}
hierarchy -top aw2
proc; flatten; opt_clean; memory_map; dffunmap; async2sync; opt_clean
rename aw2 gold
design -stash gold_d
read_verilog -sv {gate}
hierarchy -top aw2
proc; flatten; opt_clean; memory_map; dffunmap; async2sync; opt_clean
rename aw2 gate
design -stash gate_d
design -reset
design -copy-from gold_d -as gold gold
design -copy-from gate_d -as gate gate
equiv_make gold gate eq
hierarchy -top eq
equiv_simple
equiv_induct
equiv_status
"""


def cut_pair(raw_text, simp_text, work):
    import v07_equiv as ve
    a, _ = ve.cut(raw_text, "raw")
    b, _ = ve.cut(simp_text, "simplified")
    a, b = (t.replace("module aw2 (\n,\n", "module aw2 (\n", 1) for t in (a, b))   # design without hard IP
    (work / "raw_cut.v").write_text(a)
    (work / "simp_cut.v").write_text(b)
    return work / "raw_cut.v", work / "simp_cut.v"


def check_equiv(raw_text, simp_text, work, tag="equiv"):
    """-> dict(total, proven, unproven[list of names]) from yosys equiv_status."""
    ga, gb = cut_pair(raw_text, simp_text, work)
    rc, out = run_yosys(EQUIV_YS.format(gold=ga, gate=gb, work=work), tag, work)
    m = re.search(r"Found (\d+) \$equiv cells in eq:\s*\n\s*Of those cells (\d+) are proven and (\d+) are unproven", out) \
        or re.search(r"Found (\d+) \$equiv cells.*?(\d+) are proven.*?(\d+) are unproven", out, re.S)
    ok_all = "Equivalence successfully proven" in out
    unproven = re.findall(r"Unproven \$equiv \S+: (\S+) (\S+)", out)
    res = dict(rc=rc, all_proven=ok_all, unproven=[re.sub(r"_gold$", "", u[0].lstrip("\\")) for u in unproven])
    if m:
        res.update(total=int(m.group(1)), proven=int(m.group(2)), n_unproven=int(m.group(3)))
    elif ok_all:
        mt = re.search(r"Found (\d+) \$equiv cells", out)
        res.update(total=int(mt.group(1)) if mt else None, proven=int(mt.group(1)) if mt else None, n_unproven=0)
    else:
        res.update(total=None, proven=None, n_unproven=None)
    return res


def categorize(names, ports):
    cats = {"output_pad": 0, "hard_ip_input": 0, "register": 0, "other": 0}
    for n in names:
        n = n.lstrip("\\")
        if n.startswith("bb_") or n.startswith("oe_"):
            cats["hard_ip_input"] += 1
        elif n in ports:
            cats["output_pad"] += 1
        elif n.startswith(("spec_reg", "reg_")) or "$" not in n:
            cats["register"] += 1
        else:
            cats["other"] += 1
    return cats


def metrics(text):
    body = text.split("\n")
    in_mod = False
    a = inst = alw = 0
    for l in body:
        if l.startswith("module aw2"):
            in_mod = True
        if l.startswith("endmodule"):
            in_mod = False
        if not in_mod:
            continue
        if re.match(r"\s+assign ", l):
            a += 1
        elif re.match(r"\s+(CCU2D|DPR16X4C|DP8KC|PDPW8KC|EHXPLLJ|EFB|ODDRXE|BB)\b", l):
            inst += 1
        if re.match(r"\s+always\b", l):
            alw += 1
    code = [l for l in body if l.strip() and not l.strip().startswith("//")]
    n = text.count("\n") + 1
    return dict(lines=n, code_lines=len(code), assigns=a, primitive_instances=inst, always_blocks=alw,
                localparam_luts=sum(1 for l in body if "localparam [15:0]" in l))


SURVEY = [
    # (name, pre-pass script after read/proc/flatten, what to look at)
    ("word-level baseline", "opt_clean"),
    ("opt -full", "opt -full"),
    ("opt_dff", "opt_dff"),
    ("wreduce", "wreduce"),
    ("opt_share", "opt_share"),
    ("share", "share"),
    ("peepopt", "peepopt"),
    ("alumacc", "alumacc"),
    ("alumacc+extract_counter", "alumacc; opt_clean; extract_counter -maxwidth 64"),
    ("fsm_detect+fsm_extract", "fsm_detect; fsm_extract"),
    ("memory_collect", "memory_collect"),
    ("techmap+extract_fa", "techmap; opt -fast; extract_fa -fa"),
    ("techmap+extract_reduce", "techmap; opt -fast; extract_reduce"),
    ("muxcover", "techmap; opt -fast; muxcover -mux4"),
    ("pmuxtree", "pmuxtree"),
    ("techmap+abc -g AND,OR,XOR,MUX", "techmap; opt -fast; abc -g AND,OR,XOR,MUX; opt_clean"),
]


def _stat(p):
    """{cell type: count} from a yosys `stat` file (rows after the 'N cells' line)."""
    out, on = {}, False
    if not p.exists():
        return out
    for l in p.read_text().splitlines():
        if re.match(r"\s+\d+ cells\s*$", l):
            on = True
            continue
        m = re.match(r"\s+(\d+)\s+(\S+)\s*$", l)
        if on and m:
            out[m.group(2)] = out.get(m.group(2), 0) + int(m.group(1))
        elif on and not l.strip():
            on = False
    return out


KEY = ("$fa", "$alu", "$macc", "$add", "$sub", "$lt", "$le", "$gt", "$ge", "$eq", "$ne", "$mux", "$pmux",
       "$fsm", "$reduce_and", "$reduce_or", "$reduce_xor", "$_MUX_", "$_MUX4_", "$_AND_", "$_OR_", "$_XOR_",
       "$_NOT_", "$_DFF_P_", "$_DFFE_PP_", "$dff", "$memrd", "$mem_v2")


def survey(netlists, work):
    """Stock yosys passes on {tag: verilog (hard IP cut, models in-line)}.  Returns {tag: {pass: {key cells}}}."""
    res = {}
    for tag, v in netlists.items():
        res[tag] = {}
        for name, cmd in SURVEY:
            slug = re.sub(r"\W+", "_", f"{tag}_{name}")
            script = (f"read_verilog -sv {v}\nhierarchy -top aw2\nproc; flatten; opt_clean; memory_map\n{cmd}\n"
                      f"tee -o {work}/{slug}.stat stat\n")
            rc, out = run_yosys(script, slug, work)
            st = _stat(work / f"{slug}.stat")
            res[tag][name] = dict(rc=rc, total=sum(st.values()), **{k: st[k] for k in KEY if st.get(k)})
            log.info("survey %-8s %-32s rc=%d total=%d %s", tag, name, rc, sum(st.values()),
                     {k: st[k] for k in KEY if st.get(k)})
    return res


def mutate(text):
    """Flip one INIT bit of the first localparam LUT (negative control)."""
    m = re.search(r"(localparam \[15:0\] _\w+ = 16'b)([01]{16})", text)
    if not m:
        m2 = re.search(r"(assign (\w+) = )(\w+) & (\w+);", text)
        return text.replace(m2.group(0), f"assign {m2.group(2)} = {m2.group(3)} | {m2.group(4)};", 1)
    bits = list(m.group(2))
    bits[5] = "1" if bits[5] == "0" else "0"
    return text[:m.start(2)] + "".join(bits) + text[m.end(2):]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", help="board dir (informational; the raw lift is board-independent)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--raw", help="raw structural Verilog (default tmp/board_loop/<label>/<label>.v)")
    ap.add_argument("--no-formal", action="store_true")
    ap.add_argument("--control", action="store_true", help="also prove a mutated copy is rejected")
    ap.add_argument("--survey", action="store_true", help="stock-yosys pass survey on raw and simplified (cut) netlists")
    ap.add_argument("--names", nargs="?", const="", metavar="TSV",
                    help="apply anchored names (default tmp/stage/<label>/names.anchored.tsv)")
    ap.add_argument("--no-inline", action="store_true")
    ap.add_argument("--words", help="json list of FF word groups (HAL DANA, names with a _reg suffix)")
    a = ap.parse_args()
    work = REPO / "tmp" / "machxo2_simplify" / a.label
    work.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG)])
    raw_path = find_raw(a.label, a.raw)
    raw = raw_path.read_text()
    rep = dict(label=a.label, raw=str(raw_path), raw_metrics=metrics(raw))
    words = None
    if a.words:
        wl = json.loads(Path(a.words).read_text())
        words = {}
        for i, g in enumerate(g for g in wl if len(g) >= 2):
            for n in g:
                words[re.sub(r"_reg$", "", n)] = (i, len(g))
        rep["word_groups"] = len(set(v[0] for v in words.values()))
        rep["word_feedback_candidates"] = [dict(word=w, bits=b, self_feeding_bits=h) for w, b, h in rtl.word_feedback(raw, words)]
        log.info("word groups %d; self-feeding (state/counter/shift candidates) %d", rep["word_groups"], len(rep["word_feedback_candidates"]))
    # try progressively fewer transforms until the proof is complete
    ladder = [dict(), dict(do_inline=False), dict(do_inline=False, do_ccu=False), dict(do_inline=False, do_ccu=False, do_alias=False)]
    if a.no_inline:
        ladder = ladder[1:]
    chosen = None
    for opts in ladder:
        t0 = time.monotonic()
        body, st, chains = rtl.emit(raw, words=words, **opts)
        log.info("emit %s: %d lines in %.1f s; %s", opts or "all transforms", st["out_lines"], time.monotonic() - t0, st)
        if a.no_formal:
            chosen = (opts, body, st, chains, None)
            break
        eq = check_equiv(raw, body, work)
        log.info("equiv %s: %s", opts or "all", {k: v for k, v in eq.items() if k != "unproven"})
        if eq["all_proven"]:
            chosen = (opts, body, st, chains, eq)
            break
        rep.setdefault("rejected", []).append(dict(opts=opts, equiv=eq))
        (work / f"rejected_{len(rep['rejected'])}.v").write_text(body)
    if chosen is None:
        rep["verdict"] = "no variant proven; nothing emitted"
        (work / "report.json").write_text(json.dumps(rep, indent=1))
        log.error(rep["verdict"])
        return 1
    opts, body, st, chains, eq = chosen
    outd = REPO / "tmp" / "stage" / a.label
    outd.mkdir(parents=True, exist_ok=True)
    outp = outd / f"{a.label}_rtl.v"
    naming = None
    if a.names is not None:
        import rtl_names
        names_tsv = Path(a.names) if a.names else outd / "names.anchored.tsv"
        rows = rtl_names.read_rows(names_tsv)
        rename, info, skipped = rtl_names.build(body, rows)
        named = rtl_names.apply(body, rename, info)
        after = rtl_names.classify(named, info, rename)
        before = {k: 0 for k in after} | dict(total=after["total"], positional=after["total"])
        naming = dict(names=str(names_tsv), renamed=len(rename), skipped=skipped, before=before, after=after)
        if not a.no_formal:
            eqn = check_equiv(rtl_names.rename_tokens(raw, rename), named, work, "equiv_named")
            naming["equiv_named"] = eqn
            log.info("equiv named: %s", {k: v for k, v in eqn.items() if k != "unproven"})
            if not eqn["all_proven"]:
                (work / "rejected_named.v").write_text(named)
                log.error("named output not proven (%s); not written", eqn["unproven"][:8])
                rep["naming"] = naming
                (work / "report.json").write_text(json.dumps(rep, indent=1, default=str))
                return 1
        (work / f"{a.label}_rtl.positional.v").write_text(body)
        body = named
        log.info("naming: %d identifiers renamed; FFs %s -> %s", len(rename), before, after)
        print(f"FF naming: total {after['total']}  meaning-bearing(spi|pads|analyst) {after['meaning_bearing']} "
              f"(analyst {after['by_source_analyst']} spi {after['by_source_spi']} pads {after['by_source_pads']})  "
              f"structure {after['structure']}  llm(comment only) {after['llm']}  positional {after['positional']}"
              f"   [before: meaning {before['meaning_bearing']} structure {before['structure']} llm {before['llm']} positional {before['positional']}]")
    outp.write_text(body)
    if naming:
        rep["naming"] = naming
    rep.update(transforms=opts or "all", emit_stats=st, out_metrics=metrics(body), equiv=eq,
               chains=[dict(kind=c.kind, bits=c.width) for c in chains])
    if eq:
        rep["per_output"] = {"proven": eq["proven"], "undecided": eq["n_unproven"], "diverges": 0,
                             "total": eq["total"]}
    if a.control and not a.no_formal:
        bad = mutate(body)
        ctl = check_equiv(raw, bad, work, "control")
        rep["negative_control"] = dict(detected=not ctl["all_proven"], unproven=ctl["unproven"][:5])
        log.info("negative control detected: %s", rep["negative_control"])
    if a.survey:
        rep["yosys_survey"] = survey({"raw": work / "raw_cut.v", "simplified": work / "simp_cut.v"}, work)
    (outd / f"{a.label}_rtl_report.json").write_text(json.dumps(rep, indent=1, default=str))
    log.info("wrote %s", outp)
    log.info("metrics raw %s -> simplified %s", rep["raw_metrics"], rep["out_metrics"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
