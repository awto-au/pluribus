# aw2 bench probes (awto-2000#266)

- Probe designs for the Hantek 2D82 (LCMXO2-1200HC, TQFP100), built with Diamond 3.14 by `scripts/aw2_probe_build.py` (log `tmp/logs/aw2_probe_build.log`, builds `tmp/aw2_probes/<build>/impl1/probe_impl1.bit`, untracked).
- Base: awto-scope `diamond-probe` `probe_top.v` (identical to awto-2000 `tmp/diamond_probe6`): PLL + EFB hardened user-SPI slave + WISHBONE engine, framing unchanged (`[A0][reg]` read, `[A8][reg][data]` write), USERCODE `0x41573200`.
- `common/aw2_core.v`: PLL with `ICP_CURRENT=7 LPF_RESISTOR=8` (probe 1, LOCK, done on silicon) + engine; `common/aw2_idle.v`: probe6 safe idle levels.
- Rules kept: BB buffers on pins 31/32/49 with `T` driven straight from EN, no SPICR1/CR2 writes after init, engine reset on CS high, `SYSCONFIG SLAVE_SPI_PORT=ENABLE`.
- Probes: `pin_reader/`, `oddr_polarity/`, `dcc_unused/`, `stuck_reg_note/` (no design). `pll_lock` dropped (proven on silicon).
