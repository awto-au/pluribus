# dcc_unused (awto-2000#266 probe 4, pluribus#105)

Question: does a clock pass when its DCC is unprogrammed (implicit, no explicit `DCCA`)? Edge counter downstream of CLKOS (125 MHz), explicit `DCCA` vs none.

## Builds (identical sources; `dcc_cfg.vh` differs; `.bit` never committed; paths relative to worktree `/mnt/2tb/git/pluribus/.claude/worktrees/aw2-probes-266` until merged)
- `tmp/aw2_probes/dcc_used_dcc1/impl1/probe_impl1.bit`: explicit `DCCA dcc_u`, constrained `LOCATE COMP "dcc_u" SITE "DCC1"` (PAR report: `DCC site "DCC1"`). Use this one for "instance 1".
- `tmp/aw2_probes/dcc_used/impl1/probe_impl1.bit`: explicit `DCCA`, unconstrained: PAR picked `DCC0` (the map report labels it "DCC 1"; PAR site is DCC0).
- `tmp/aw2_probes/dcc_none/impl1/probe_impl1.bit`: no `DCCA` (map: `Number of DCCA: 0 of 8`); counter clocked by the PLL clock directly (implicit DCC, no DCC mode bit).
- Sources: `top.v`, `../common/*.v`; `dcc_*.lpf/.ldf`, `dcc_used.vh` / `dcc_none.vh` (+ `dcc_used_dcc1.*`, same cfg as `dcc_used`).

## Design
- 16-bit free-running counter in the downstream clock (`dclk`: DCCA output, or CLKOS directly), gray-coded, 2-FF synced into the 62.5 MHz engine clock.
- Every 1024 engine clocks (16.384 us) the engine computes delta = gray-decoded count - previous count.
- Engine clock (CLKOS2) and all board outputs as probe6/`aw2_idle.v`; ENCA/ENCB driven from CLKOS ODDRs as probe6.

## SPI registers (framing as probe6: `[A0][reg]` -> dummy bytes until != FF -> `00` -> data)
- `0x05..0x0B` ident `A W 2 P R O 01`; `0x0C` = `0x14`; `0x10..0x13` scratch r/w; `0x00` bit7 = PLL LOCK (expect 1).
- `0x20` delta low, `0x21` delta high (little endian 16-bit)
- `0x22` window counter (8-bit, increments every 16.384 us; must differ between two reads)

## Expected readback / meaning
- delta = 0x0800 (2048, 125 MHz x 16.384 us), +-2, in all builds that pass a clock.
- All three builds read 0x0800 +-2 -> an unprogrammed (implicit) DCC passes the clock exactly like an explicit DCCA on DCC0/DCC1.
- `dcc_none` reads 0x0000 or the counter does not advance while `dcc_used*` reads 0x0800 -> the unprogrammed path does not pass a clock when no DCCA is instantiated (then V07 relies on programmed DCC bits).
- `dcc_used_dcc1` != `dcc_used` -> DCC site matters.
- Registers other than 0x20..0x22 read 0; window counter frozen -> the engine clock is dead (check 0x00 bit7).

## Confirmed in the bits (decoded `.config`, 2026-12-15)
- lint PASS all three; PLL `ICP_CURRENT=7 LPF_RESISTOR=8`; USERCODE `41573200` present.
- No `DCC<n>.MODE` enum appears in any build, with or without `DCCA` (tile CENTER4/CENTER_B carry `DCC<n>.MODE {{DCCA|NONE}}` bits `F26B0`-style; the decoded configs have no CENTER4/CENTER_B tile, only CENTER6-8 clock-spine arcs). The explicit DCCA on DCC1 is therefore not visible as a mode word in the native decode; the builds differ only in clock-tree arcs (`G_CLKI#_DCC`/`G_VPRX` selects), which also move with PAR placement. This is a decoder-side finding for pluribus#105: either `DCCA` sets no mode bit, or the CENTER4 bits are not decoded.
