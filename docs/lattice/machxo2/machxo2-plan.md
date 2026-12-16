# MachXO2 work plan (V07 lift + 2D82 gateware)

Last reviewed 2026-12-15. Running numbers: [aw2-lift-status.md](../../aw2-lift-status.md). How to run the stages: [pipeline.md](../../pipeline.md).

## The loop

Two loops; the first makes the second trustworthy.

### A. Sample loop: Diamond specimens until the lift is perfect

1. Build small known designs with Diamond (fuzz 2,779 / constructs 208 / coverage 54 / globals 9; new specimens per construct when a gap shows).
2. Lift each one; compare with Diamond's own placed/routed view (`scripts/machxo2_gate.py`).
3. Fix the top fault class; add specimens for anything not exercised.
4. Repeat until every category is 100% matched. Missing, extra and wrong are all faults.

### B. Full V07 loop: bitstream → named → simplified → rebuilt

| step | what | tool | state |
|---|---|---|---|
| 1. Examine | decode + lift the V07 bitstream | `scripts/run_pipeline.py --board boards/aw2-2d82auto --label V07` | works; fault rates from loop A |
| 2. Name | apply the board's TSV maps (pins, nets, SPI registers, cell names) | `load.py` (pins/nets), `annotate.py` (spi_registers, cell_names), `auto_name.py` | works, but the TSVs date from 2026-07; refresh requested from awto-2000 (awto-2000#265) |
| 3. Simplify | raise the gate netlist to readable RTL (counters, shift regs, muxes, FSMs, register file) | `reach3.py`, `patterns.py`, `chains.py` only find structures; RTL-raising stage: `lifters/machxo2_rtl.py` + `scripts/machxo2_simplify.py` (#245) emit `tmp/release/<label>/<label>_rtl.v`, each output yosys-equivalence-checked against the raw lift; strip-and-match templates (#203) cover FSM / wider cones | in progress |
| 4. Rebuild | emit Verilog → Diamond → decode → compare with the original | `scripts/aw2_roundtrip.py` | LUT INIT 1,036 / (1,036 + 221 + 48 + 0) = 79.39%, registers 910 / (910 + 160 + 20 + 0) = 83.49% (2026-12-15) |

- Done when the rebuilt image matches the original and the simplified RTL still rebuilds to it.
- External input comes from awto-2000 (MCU firmware RE, `fpga_spi.h`, bench). Single source there; pluribus reads it, never copies (awto-2000#265).
- Silicon ground truth: the bench loads probe builds and reads values back over the EFB SPI slave where the lift is missing data or looks wrong (awto-2000#266: PLL LOCK done; pin reader, ODDR clock polarity, unused DCC, stuck register: probe builds in progress, `boards/aw2-2d82auto/probes/`).

## Goal

The EFB SPI slave, for two consumers (#100, 2026-12-14):
- **Lift:** V07 (Hantek, LCMXO2-1200 TQFP100) recovered completely, real SPI transport included.
- **Emit:** replacement gateware for the Hantek 2D82 board (load plan: awto-2000#257).

## Decisions (Dan, 2026-12-15)

- Both tracks run in parallel.
- 2D82 gateware is built with **Diamond 3.14** for now; open-toolchain EFB emission (decode the EFB config bits for nextpnr/Trellis) is deferred.
- Push `main` to origin after each gated batch (below), never mid-batch.
- Bench (BMP, console, FPGA loads) is run only by the awto-2000 coordinating session; pluribus hands over a `.bit` plus expected console output.

## Pipeline

### Recovery (per bitstream)

`scripts/run_pipeline.py --board boards/aw2-2d82auto --label V07`:
decode → iomap → `load.py` (lift: cells/nets/arcs, hard IP) → `reach.py`…`reach4.py` → `report.py` → `out/V07.v`.

### Verification (what counts as evidence)

| check | script | oracle | headline form |
|---|---|---|---|
| Fabric decode vs Diamond, 4 sets (old 2,779 / constructs 208 / coverage 54 / globals 9) | `scripts/machxo2_gate.py` | Diamond builds of known designs | matched / (matched + missing + extra + wrong) for pips, nets, register clk/ce/lsr/d |
| Real-design rebuild | `scripts/aw2_roundtrip.py` | lifted V07 → Diamond → decode vs original | same form, per LUT INIT and per register |
| Formal equivalence | `#37` (in progress) | source `.v` of corpus targets | proven / (proven + failed + error + not-attempted) |
| Built-image safety | `scripts/machxo2_bit_lint.py` | rules proven on the bench | pass / fail |

- Missing = fault, same as wrong. A rise in any category is a regression.
- `globals` needs its Diamond outputs built first: `scripts/machxo2_construct_build.py --dir corpus/machxo2/globals` (outputs are untracked).

## Track 1: V07 lift

| issue | item | state |
|---|---|---|
| #100 | EFB inputs | 21 in / 9 out; oracle 20 / (20 + 0 + 1 + 0); WBCLKI wrong (global spine, #109) |
| #113 | FFs with constant D, undriven nets | fixed: 1 / 1,105 FFs with unresolved D (DPRAM write pin unconnected), 5 legitimately `1'b1`; unresolved D is now an undriven net, never `1'b0` (2026-12-15). Rebuild LUT INIT 1,034 / (1,034 + 223 + 50 + 0) = 79.11% |
| #127 | input DDR, stuck registers, rebuild headline | V07 has no input DDR (ADC pads are plain inputs); IDDRXE lifted for corpus designs (Diamond specimens). 2 stuck registers (1 absorbing-0 logic, 1 undriven cone). Rebuild LUT INIT 1,036 / (1,036 + 221 + 48 + 0) = 79.39%, registers 910 / (910 + 160 + 20 + 0) = 83.49% (2026-12-15). ODDR clock polarity not decodable: bench probe awto-2000#266 |
| #150 | shift-register detection | fixed 2026-12-15 (walk keyed by net instead of cell; 0 → 51 chains on V07, not oracle-checked) |
| #105 | pips: 63% matched, the largest fault class | breakdown landed (`scripts/machxo2_pip_breakdown.py`); ~30% is the global clock tree spelled two ways (scoring fixed: 1:1 alias pairing); pad/IO ~24k; real fault found: `JDI*>JQ*` 3,106 missing (direct pad input mux bit). Sample 61.1% → 70.6% |
| #37 | corpus formal equivalence, defect map | agent running |
| #84 | LEC past depth 52 (EFB SPI readback model) | unblocked (EFB emitter landed) |
| #49 / #38 | simulation with hard IP / structural round-trip | downstream of #113, #127, EFB emitter |

## Track 2: 2D82 gateware (Diamond)

| item | state |
|---|---|
| EFB SPI slave on silicon | works (awto-2000#257) |
| PLL LOCK never asserts | cause found: `ICP_CURRENT` / `LPF_RESISTOR` must be synthesis attributes, else Diamond writes 0 (`pll_oracle.py --loop-filter`). Emitter fixed (52df25c4c). **Proven on silicon 2026-12-15: LOCK = 1** (awto-2000#266). |
| EFB SPI emission in lifted Verilog (BB pads, no TSMUX INV, 0x72 preload) | landed 25e46a8eb: rebuild reproduces the stock 0x72 SPI payload, lint passes, input side 20 / 21. Not bench-proven |
| Safety lint (`SLAVE_SPI_PORT` ENABLE, no TSMUX INV on EFB SPI pads) | landed 2b030dd3a; run on every `.bit` before a CF write |
| EBR init patching without resynthesis (#102) | landed e83a02dba: `scripts/machxo2_ebr_patch.py` (list / dump / patch); patched `.bit` equals the Diamond build of the same change except the header date. Zero-init EBRs have no stream section and are refused |
| run_pluribus tilemap crash (removed `ebr_ports` table) | awto-2000#260, fixed in awto-2000 |
| open-toolchain EFB emission | deferred (decision above) |

## Process

1. Agents (sonnet) work in their own git worktrees and commit there; no push, no gate runs (gate runs share `corpus/` outputs and would clobber each other).
2. Coordinator reviews each branch, merges to `main`, removes the worktree and branch.
3. One full four-set gate per batch; no fault category may rise.
4. Update the CLAUDE.md headline from that gate run, then scrub (secrets, closed-source binaries/hashes) and push.
5. Findings go in the issue when found; questions for Dan go to `needs-dan` issues or a pop-up.

## Open

- CLAUDE.md gate headline says "11 global-network designs"; there are 9. Correct with the next gate run.
- `lift_summary.py` compares `n_patterns` across all pattern types; should be per type (#150 follow-up).
- `annotate.py` reads `spi_registers.tsv` / `cell_names.tsv` only from the board dir; needs `board.toml [files]` entries so they can live in awto-2000.
