# stuck_reg_note: `spec_reg_r3c11_0` (awto-2000#266 probe 5, pluribus#127)

No new design. This needs the stock V07 image, not a probe build.

## What the lift says
- `out/V07.v` (lift of `awto-2000/fpga/hantek/v7/FPGA_V07.bin`): `spec_reg_r3c11_0`, clock `spec_clk_2`.
  - `if (lut_r3c10_Ck1) q <= 0; else q <= lut_r3c11_Ak0;`
  - `lut_r3c11_Ak0 = spec_reg_r3c10_q_4 & spec_reg_r4c18_q_7`; `lut_r3c10_Ck1 = ~spec_reg_r3c10_q_4 & spec_reg_r4c18_q_7`
  - 0 is absorbing: set needs `q4 & q7`, clear needs `~q4 & q7`; q starts 0 and nothing else sets it.
- `spec_reg_r3c10_4` (same tile) has the same clear term; both are the "ADC ctrl counter reset" pair (annotation `spec_adc_ctrl_en`).

## Is it exposed over SPI?
- No SPI register maps to it directly. `spi_registers.tsv` lists READ 0x00 STATUS (bit1 DATA_READY), 0x01 WRITE_PTR, 0x03 END_ADDR, 0x05 IDENT; none is tied to this flop in the lift.
- Forward cone of `spec_reg_r3c11_q_0` in `out/V07.v` (282 signals, parsed with a dependency walk over assigns and FF blocks):
  - reaches EFB inputs `JWBDATI1` (via `spec_reg_r3c5_q_7`) and `JWBDATI2` (via `spec_reg_r3c6_q_0`): bits 1 and 2 of the byte the fabric writes into the EFB SPI core (the TXDR read-data path).
  - reaches no board output pad.
  - also feeds `lut_r3c12_Ak0` -> `spec_reg_r3c12_0` -> `spec_reg_r5c17_7` -> `spec_carry_r2c4_Dk1` -> `lut_r5c12_Bk1` (= `spec_awg_reg_ce`, CE of the AWG staging regs at r3c19..).
- Which host-visible SPI register carries WBDATI1/2 is not resolved by the lift (the address decode sits in the same cone). No register is claimed.

## Bench procedure on the stock V07 image
- Load stock V07 (not a probe). Read every READ-bank register after reset and after capture use (`fpga rd <reg>` over the ident-capable path); compare bits 1 and 2 of each byte.
- Result reading:
  - bits 1/2 never change across reset, arm and capture, in any register -> consistent with a stuck-at-0 flop (lift correct that 0 is reachable only).
  - bits 1/2 of some register change -> that register carries the cone; log its address, then correlate with ADC-ctrl activity (`q4 & q7` must have been seen). A flop that goes to 1 means the lift is missing a set path.
- Not a pass/fail on its own: the cone contains 282 signals, so a change in bits 1/2 does not isolate this one flop.
