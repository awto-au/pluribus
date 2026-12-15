# pin_reader (awto-2000#266 probe 2)

Every non-dedicated pad of the LCMXO2-1200HC TQFP100 as a plain `INPUT_LVTTL33` input; levels and a per-pin "toggled since clear" latch are read over the EFB SPI slave. No pad is an output.

## Builds (Diamond 3.14, one `.bit` each, USERCODE `0x41573200`, `SLAVE_SPI_PORT=ENABLE`)
- `tmp/aw2_probes/pin_reader_nopull/impl1/probe_impl1.bit`: PULLMODE NONE
- `tmp/aw2_probes/pin_reader_up/impl1/probe_impl1.bit`: PULLMODE UP
- `tmp/aw2_probes/pin_reader_down/impl1/probe_impl1.bit`: PULLMODE DOWN
- Paths are relative to the pluribus worktree `/mnt/2tb/git/pluribus/.claude/worktrees/aw2-probes-266` until merged; `.bit` files are untracked (never committed).
- Pin 2 (XTAL_FB, crystal XO node) is PULLMODE NONE in all three builds so the oscillator is not biased.
- Sources: `top.v` + `../common/aw2_core.v`; pin maps `pin_reader_*.lpf`, project `pin_reader_*.ldf` (flat copy next to the sources is what the build uses; `scripts/aw2_probe_build.py` stages it).

## Pads excluded (14) and why
- pin 1: clk_in: PLL reference (PLL ref + engine clock)
- pin 27: EFB SPI chip select (fabric input of the engine)
- pin 31: EFB SPI SCK (hard-wired)
- pin 32: EFB SPI MISO (hard-wired)
- pin 49: EFB SPI MOSI (hard-wired)
- pin 48: SN, sysCONFIG slave enable (dedicated)
- pin 76: DONE (dedicated)
- pin 77: INITN (dedicated)
- pin 81: PROGRAMN (dedicated)
- pin 82: JTAGENB (dedicated)
- pin 90: TMS (JTAG)
- pin 91: TCK (JTAG)
- pin 94: TDI (JTAG)
- pin 95: TDO (JTAG)

## Board risk
- All board-driven outputs (DAC, AFE 74HC595 chains, AWG mute, FAST, ENCA/ENCB, PWM) float in the no-pull build; the pull-up/down builds hold them at one level. 74HC595 inputs floating can chatter the AFE relays. Intended by the request ("don't make any pad an output"); load with the input BNCs disconnected.

## SPI register map (framing: `[A0][reg]` -> dummy bytes until != FF -> `00` marker -> data; write `[A8][reg][data]`)
- `0x05..0x0B` ident `A W 2 P R O 01`; `0x0C` = `0x12` (pin_reader); `0x10..0x13` scratch r/w; `0x00` bit7 = synced PLL LOCK.
- `0x20..0x28` level, `0x30..0x38` latch ("toggled since last clear"); bit = i mod 8 of byte i div 8 (table below); bits 66..71 read 0.
- Write any byte to `0x1F` clears all latches. Latches also clear at reset. Read the latch, then write 0x1F, then act on the board, then read again.
- Inputs are 2-FF synced to the 62.5 MHz engine clock: pulses shorter than ~16 ns can be missed.

| bit i | regs (level / latch) | bit | pin | iodb/pins.tsv dir | pins.tsv label |
|---|---|---|---|---|---|
| 0 | 0x20 / 0x30 | 0 | 2 | out | XTAL_FB |
| 1 | 0x20 / 0x30 | 1 | 3 | out | pin3 |
| 2 | 0x20 / 0x30 | 2 | 4 | out | pin4 |
| 3 | 0x20 / 0x30 | 3 | 7 | ? | (not in pins.tsv) |
| 4 | 0x20 / 0x30 | 4 | 8 | out | U7_DS? |
| 5 | 0x20 / 0x30 | 5 | 9 | out | U7_SHCP? |
| 6 | 0x20 / 0x30 | 6 | 10 | out | U7_STCP? |
| 7 | 0x20 / 0x30 | 7 | 12 | ? | (not in pins.tsv) |
| 8 | 0x21 / 0x31 | 0 | 13 | ? | (not in pins.tsv) |
| 9 | 0x21 / 0x31 | 1 | 14 | ? | (not in pins.tsv) |
| 10 | 0x21 / 0x31 | 2 | 15 | ? | (not in pins.tsv) |
| 11 | 0x21 / 0x31 | 3 | 16 | ? | (not in pins.tsv) |
| 12 | 0x21 / 0x31 | 4 | 17 | ? | (not in pins.tsv) |
| 13 | 0x21 / 0x31 | 5 | 18 | ? | (not in pins.tsv) |
| 14 | 0x21 / 0x31 | 6 | 19 | ? | (not in pins.tsv) |
| 15 | 0x21 / 0x31 | 7 | 20 | ? | (not in pins.tsv) |
| 16 | 0x22 / 0x32 | 0 | 21 | ? | (not in pins.tsv) |
| 17 | 0x22 / 0x32 | 1 | 24 | ? | (not in pins.tsv) |
| 18 | 0x22 / 0x32 | 2 | 25 | ? | (not in pins.tsv) |
| 19 | 0x22 / 0x32 | 3 | 28 | ? | (not in pins.tsv) |
| 20 | 0x22 / 0x32 | 4 | 29 | ? | (not in pins.tsv) |
| 21 | 0x22 / 0x32 | 5 | 30 | ? | (not in pins.tsv) |
| 22 | 0x22 / 0x32 | 6 | 34 | ? | (not in pins.tsv) |
| 23 | 0x22 / 0x32 | 7 | 35 | out | DAC_PD |
| 24 | 0x23 / 0x33 | 0 | 36 | out | DAC_D0 |
| 25 | 0x23 / 0x33 | 1 | 37 | out | DAC_D1 |
| 26 | 0x23 / 0x33 | 2 | 38 | out | DAC_D2 |
| 27 | 0x23 / 0x33 | 3 | 39 | out | DAC_D3 |
| 28 | 0x23 / 0x33 | 4 | 40 | out | DAC_D4 |
| 29 | 0x23 / 0x33 | 5 | 41 | out | DAC_D5 |
| 30 | 0x23 / 0x33 | 6 | 42 | out | DAC_D6 |
| 31 | 0x23 / 0x33 | 7 | 43 | out | DAC_D7 |
| 32 | 0x24 / 0x34 | 0 | 45 | out | DAC_D8 |
| 33 | 0x24 / 0x34 | 1 | 47 | ? | (not in pins.tsv) |
| 34 | 0x24 / 0x34 | 2 | 51 | out | DAC_D9 |
| 35 | 0x24 / 0x34 | 3 | 52 | out | DAC_D10 |
| 36 | 0x24 / 0x34 | 4 | 53 | out | DAC_D11 |
| 37 | 0x24 / 0x34 | 5 | 54 | out | DAC_CLK |
| 38 | 0x24 / 0x34 | 6 | 57 | ? | (not in pins.tsv) |
| 39 | 0x24 / 0x34 | 7 | 58 | ? | (not in pins.tsv) |
| 40 | 0x25 / 0x35 | 0 | 59 | ? | (not in pins.tsv) |
| 41 | 0x25 / 0x35 | 1 | 60 | out | ? |
| 42 | 0x25 / 0x35 | 2 | 61 | out | ? |
| 43 | 0x25 / 0x35 | 3 | 62 | out | U1_DS |
| 44 | 0x25 / 0x35 | 4 | 63 | out | U1_SHCP |
| 45 | 0x25 / 0x35 | 5 | 64 | out | U1_STCP |
| 46 | 0x25 / 0x35 | 6 | 65 | out | ADC_ENCA |
| 47 | 0x25 / 0x35 | 7 | 66 | in | ADC_D7A |
| 48 | 0x26 / 0x36 | 0 | 67 | in | ADC_D6A |
| 49 | 0x26 / 0x36 | 1 | 68 | in | ADC_D5A |
| 50 | 0x26 / 0x36 | 2 | 69 | in | ADC_D4A |
| 51 | 0x26 / 0x36 | 3 | 70 | in | ADC_D3A |
| 52 | 0x26 / 0x36 | 4 | 71 | in | ADC_D2A |
| 53 | 0x26 / 0x36 | 5 | 74 | in | ADC_D1A |
| 54 | 0x26 / 0x36 | 6 | 75 | in | ADC_D0A |
| 55 | 0x26 / 0x36 | 7 | 78 | ? | (not in pins.tsv) |
| 56 | 0x27 / 0x37 | 0 | 83 | in | ADC_D0B |
| 57 | 0x27 / 0x37 | 1 | 84 | in | ADC_D1B |
| 58 | 0x27 / 0x37 | 2 | 85 | in | ADC_D2B |
| 59 | 0x27 / 0x37 | 3 | 86 | in | ADC_D3B |
| 60 | 0x27 / 0x37 | 4 | 87 | in | ADC_D4B |
| 61 | 0x27 / 0x37 | 5 | 88 | in | ADC_D5B |
| 62 | 0x27 / 0x37 | 6 | 96 | in | ADC_D6B |
| 63 | 0x27 / 0x37 | 7 | 97 | in | ADC_D7B |
| 64 | 0x28 / 0x38 | 0 | 98 | out | ADC_ENCB |
| 65 | 0x28 / 0x38 | 1 | 99 | out | ? |

## Expected readback / meaning
- Same board state, three builds, compare level bits:
  - bit identical in all three -> driven by something on the board (a trace driver or a strong pull), direction/function claim "driven" holds.
  - 1 in pull-up and 0 in pull-down (no-pull anything) -> floating / undriven input.
  - ADC data pads (pins 66-75, 83-88, 96, 97; labelled `ADC_D*` in pins.tsv) with latch bits set while the board runs -> the ADC drives them as plain inputs (pluribus#127: no DDR). The FPGA does not drive ENCA/ENCB in this probe, so the ADC may hold static data; try with the stock image running first for a reference.
  - pins.tsv `out` pads (DAC, AFE, FAST): level reflects whatever the board net sees with the FPGA tristated; a pull-state-following bit means no external driver.
- Config check of each `.bit`: lint PASS; all 66 pads decode `PIO*.BASE_TYPE INPUT_LVTTL33`, no `OUTPUT`/`BIDIR` type on any pad; PULLMODE NONE (all 66) / UP (65, pin 2 NONE) / DOWN (65, pin 2 NONE; the decoder names the DOWN bit pattern `FAILSAFE` because both share bits `!F8B0 !F12B0` in `PIC_*/bits.db`); PLL `ICP_CURRENT=7 LPF_RESISTOR=8`.
