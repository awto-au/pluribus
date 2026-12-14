# MachXO2 work plan (V07 lift + 2D82 gateware)

Last reviewed 2026-12-15. Running numbers: [aw2-lift-status.md](../../aw2-lift-status.md). How to run the stages: [pipeline.md](../../pipeline.md).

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
| #113 | FFs with constant D, undriven nets | mostly fixed 2026-10-24 (64 → 5); agent re-measuring on today's main |
| #127 | input DDR (ADC pads, IDDRXE), 22 stuck registers, rebuild headline | agent running |
| #150 | shift-register detection | fixed 2026-12-15 (walk keyed by net instead of cell; 0 → 51 chains on V07, not oracle-checked) |
| #105 | pips: 63% matched, the largest fault class | agent running (breakdown + Diamond per-net routing oracle) |
| #37 | corpus formal equivalence, defect map | agent running |
| #84 | LEC past depth 52 (EFB SPI readback model) | waits on EFB emitter |
| #49 / #38 | simulation with hard IP / structural round-trip | downstream of #113, #127, EFB emitter |

## Track 2: 2D82 gateware (Diamond)

| item | state |
|---|---|
| EFB SPI slave on silicon | works (awto-2000#257) |
| PLL LOCK never asserts | cause found: `ICP_CURRENT` / `LPF_RESISTOR` must be synthesis attributes, else Diamond writes 0 (`pll_oracle.py --loop-filter`). Emitter fixed (52df25c4c). **Not yet bench-proven.** |
| EFB SPI emission in lifted Verilog (BB pads, no TSMUX INV, 0x72 preload, WBCLKI from PLL CLKOS2) | agent running (#100) |
| Safety lint (`SLAVE_SPI_PORT` ENABLE, no TSMUX INV on EFB SPI pads) | landed 2b030dd3a; run on every `.bit` before a CF write |
| EBR init patching without resynthesis | agent running (#102) |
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
- 6 tests fail on `main` (Cyclone IV housekeeping, #202).
- `verilog-efb-config` branch: 2 July commits not on main (#57, #49); check whether they are superseded (#201).
- `lift_summary.py` compares `n_patterns` across all pattern types; should be per type (#150 follow-up).
