# oddr_polarity (awto-2000#266 probe 3)

Question: does ODDRXE `SCLK = clk` vs `~clk` differ on silicon (Diamond decodes both with IOLOGIC `CLKIMUX INV / CLKOMUX INV`, pluribus#127)? Result is read over SPI, no scope.

## Builds (identical sources; only `oddr_cfg.vh` differs)
- `tmp/aw2_probes/oddr_normal/impl1/probe_impl1.bit`: `oddr_normal.vh`, SCLK = clkos2
- `tmp/aw2_probes/oddr_inv/impl1/probe_impl1.bit`: `oddr_inv.vh`, SCLK = ~clkos2 (Diamond puts an INV LUT on the clock net)
- Paths relative to the worktree `/mnt/2tb/git/pluribus/.claude/worktrees/aw2-probes-266` until merged; `.bit` never committed.
- Sources: `top.v`, `../common/aw2_core.v`, `../common/aw2_idle.v`; `oddr_*.lpf/.ldf`.

## Design
- `oddr_a`: ODDRXE D0=1 D1=0, SCLK = clkos2 (62.5 MHz) or its inverse, Q -> `BB` (T=0) on ENCA, pin 65. The BB output (pad input) feeds three fabric samplers: posedge clkos2 (t0), negedge clkos2 (t0+8 ns), posedge clkop 250 MHz resynced (t0-4 ns).
- Each sampler is counted over a 255-clk window (1 count per sample where the pad read 1).
- ENCB (pin 98) is driven as probe6 (125 MHz ODDR); all other board outputs idle as probe6 (`aw2_idle.v`).
- Internal loopback of the ODDR is not possible: ODDRXE Q only reaches the pad IOLOGIC, not fabric. The pad readback replaces it.

## Pad choice (pin 65, ENCA)
- pins.tsv: `ADC_ENCA`, FPGA output to U31 pin 47, already driven by the proven probe6 ODDR on silicon (125 MHz). Driving a 62.5 MHz 50% pattern into the same ADC encode input is no riskier than probe6; no other pad has recorded board connectivity for an ODDR-capable spare (pins not in pins.tsv are untraced, not shown unconnected).
- No pad was proven unconnected; none was guessed. ADC sampling is irrelevant to this probe.

## SPI registers (framing as probe6: `[A0][reg]` -> dummy bytes until != FF -> `00` -> data)
- `0x05..0x0B` ident `A W 2 P R O 01`; `0x0C` = `0x13`; `0x10..0x13` scratch r/w; `0x00` bit7 = PLL LOCK (expect 1).
- `0x20` window counter (increments every 255 clk = 4.08 us; wraps; must change between two reads)
- `0x21` r_pos: ones counted at posedge clkos2 over the last window (0..255)
- `0x22` r_neg: same at negedge clkos2
- `0x23` r_op: same at clkop-sampled phase
- `0x24` bits [2:0] = {op, neg, pos} instantaneous samples

## Expected readback / meaning
- Each of 0x21/0x22/0x23 is 0 or 255 in a healthy run (pad wave is synchronous to the sampler clock). A value strictly between means that sampler sits on a pad edge; ignore it, use the others.
- Within one build: `r_pos + r_neg = 255` (negedge sample is half a 16 ns period away).
- Across builds, per sampler:
  - `oddr_inv` = 255 - `oddr_normal` for r_pos, r_neg and r_op (0x24 bits flipped) -> polarity IS honoured on silicon, and is encoded by the inverter on the clock net, not by a distinct IOLOGIC bit.
  - identical across builds -> polarity not honoured by the ODDR clock path (ODDR ignores the inversion).
  - Pad reads constant 0 or 255 in both builds, the same for all three samplers, and r_pos+r_neg != 255 -> pad readback path not working (BB input), result inconclusive.
- Note: the Diamond decode for this pad prints `BASE_TYPE OUTPUT_MIPI` for the BB (bidir) pad (pin 98's plain output prints `OUTPUT_SSTL25_I`); the PAR report says `LVTTL33_BIDI`. If readback is dead, that is the first suspect.

## Confirmed in the bits (decoded `.config`, 2026-12-15)
- lint PASS both; PLL `ICP_CURRENT=7 LPF_RESISTOR=8`; USERCODE `41573200` present.
- Pad 65 tile (PIOC/IOLOGICC): `MODE IDDR_ODDR`, `CLKIMUX INV`, `CLKOMUX INV`, `DATAMUX_ODDR IOLDO`, DRIVE 24, PULLMODE UP: identical in `oddr_normal` and `oddr_inv` (confirms pluribus#127: the IOLOGIC bits do not encode the SCLK polarity here).
- The two `.bit` files differ in routing and global-clock arcs (PAR placement and the INV on the clock net), not in pad bits. The Diamond netlist of `oddr_inv` has `INV i4852 (.A(clk), .Z(clk_N))` driving `oddr_a.SCLK`.
