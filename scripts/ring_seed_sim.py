#!/usr/bin/env python3.15t
"""Prove the V07 AFE ring is seeded (#208): extract its FF blocks from a lifted V07.v and
simulate with iverilog.  Usage: ring_seed_sim.py <V07.v>  (log: tmp/logs/ring_seed_sim.log)
Ring = every FF in the clock-enabled always blocks whose LSR is the ring reset FF reg_r7c13_4 (resolved by ff_names); each block's CE
net (name varies with the board net TSV) is driven from one free `ce`.  PASS = exactly one stage high after reset and the
token visits all 32 stages, one shift per enabled clock."""
import re, sys
from pathlib import Path
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import ff_names  # noqa: E402
import heavy_guard  # noqa: E402
src = Path(sys.argv[1]).read_text()
log = REPO / "tmp/logs/ring_seed_sim.log"
log.parent.mkdir(parents=True, exist_ok=True)
# ring reset FF = positional reg_r7c13_4; its identifier (and Q-net aliases) resolved by ff_names, not by spelling
rst = ff_names.load("V07", raw=sys.argv[1], report=REPO / "tmp/stage/V07/V07_rtl_report.json.none")("reg_r7c13_4")
assert rst, "ring reset FF reg_r7c13_4 not in the raw lift"
lsr_ids = {rst} | set(re.findall(rf"^    assign (\w+) = {re.escape(rst)};", src, re.M))
blocks = [(clk, ce, l, b) for clk, ce, l, b in re.findall(
    r"// \d+ FFs — clk=(\S+)  CE=(\S+)  LSR=(\S+)\n"
    r"(    always @\(posedge \S+\) begin\n.*?\n    end\n)", src, re.S) if l in lsr_ids]
clks = {c for c, _, _, _ in blocks}
assert len(clks) == 1, clks
CLK = clks.pop()
ces = sorted({ce for _, ce, _, _ in blocks})
lsr_names = {l for _, _, l, _ in blocks}
assert len(lsr_names) == 1, lsr_names
lsr_net = lsr_names.pop()
body = "".join(b for _, _, _, b in blocks)
# ring FFs: scalar regs or bits of a vector reg (shift registers are emitted as `reg [31:0] name`)
regs = sorted(set(re.findall(r"([A-Za-z_]\w*(?:\[\d+\])?) <=", body)))
assert len(regs) == 32, len(regs)
tb = ["module t; reg clk=0, lsr=0, ce=1;",
      f"wire {CLK}=clk, {lsr_net}=lsr, " + ", ".join(f"{c}=ce" for c in ces) + ";"]
for base in sorted({re.sub(r"\[\d+\]", "", r) for r in regs}):
    m = re.search(rf"^\s*reg (?:\[(\d+):0\] )?{base} = (?:(\d+)'h([0-9a-fA-F]+)|(1'b[01]));", src, re.M)
    assert m, base
    if m.group(1):
        tb.append(f"reg [{m.group(1)}:0] {base} = {m.group(2)}'h{m.group(3)};")
        tb += [f"wire {base}{k}_q = {base}[{k}];" for k in range(int(m.group(1)) + 1)]   # per-bit Q aliases
    else:
        tb.append(f"reg {base} = {m.group(4)};")
bases = {re.sub(r"\[\d+\]", "", r) for r in regs}
tb += [f"wire {n} = {r};" for n, r in re.findall(r"^    assign (\w+) = (\w+);\s*// Q output", src, re.M) if r in bases]   # scalar Q nets
tb += [body, "wire [31:0] v = {" + ",".join(regs) + "};",
       "integer i, hit=0; reg [31:0] seen=0;", "always #5 clk=~clk;",
       "initial begin",
       "  #1 $display(\"INIT ones=%0d\", $countones(v));",
       "  #3 lsr=1; #10 lsr=0; $display(\"AFTER_LSR ones=%0d\", $countones(v));",
       "  for (i=0;i<40;i=i+1) begin @(posedge clk); #1; if ($countones(v)==1) seen=seen|v; end",
       "  $display(\"ONEHOT visited=%0d of 32 final_ones=%0d\", $countones(seen), $countones(v)); $finish; end",
       "endmodule"]
d = REPO / "tmp/ring_sim"; d.mkdir(parents=True, exist_ok=True)
(d / "t.v").write_text("\n".join(tb))
for cmd in (["iverilog", "-g2012", "-o", str(d / "t.vvp"), str(d / "t.v")], ["vvp", str(d / "t.vvp")]):
    r = heavy_guard.guarded(cmd)   # #122, #236
    if r.returncode:
        sys.exit(f"{cmd[0]} failed (rc {r.returncode}): {r.stderr[-500:]}")
out = r.stdout
log.write_text(out); print(out)
sys.exit(0 if "visited=32 of 32" in out else 1)
