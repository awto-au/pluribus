# MachXO2 Diamond routing oracle (#105)

Diamond 3.14 exports the placed + routed design of every MachXO2 fuzz target; `scripts/machxo2_oracle_compare.py` checks the pluribus decode + lift against it.
Numbers below: full corpus run, 2026-10-23, Diamond 3.14.0.75.2, worktree at the commit that adds this file.

## Tools

- `ncdread <ncd>`: per comp, its site (`R9C11A`; pads by package pin), full config string, pin -> net.
- `ncd2nmc -r -io <keep.txt> -o out.nmc <ncd>`: binary hard macro holding every routed net, arc by arc.
  - `-io` is required. Without it ncd2nmc deletes every I/O comp and **unroutes any net a pad drives** (log: `This sigpin is driver. The whole signal is unrouted.`). `keep.txt` = one comp name per line (all comps whose ncdread site is a pin number).
  - `-p` changes nothing (placement is always kept). `-noglobal`: no difference on `clkdivc_div2` or `dcca` (DCC comp and full clock tree kept either way).
- `ncdread` also reads `.nmc`: prints the comp list, reference comp and `relplaceinfo` (used to confirm the placement trailer below).
- `arcdump -ncd <ncd>`: device arc dump (4 MB), not the design's routing; unused here.

## `.nmc` format

Big-endian, unaligned. Parser: `scripts/diamond_oracle_parse.py` `parse_nmc()`; it dies unless the walk ends exactly at EOF.

- Header: `u16 F0A1`; 3 x (`u32 F0F00132`, `u16 B65D`, `u16`, `u16`) = versions (2,2),(2,2),(3,3); cstr macro name, arch (`xo2c00`), device, package, speed.
  - One extra `00` byte follows when the macro keeps no I/O comp (seen without `-io`); not present in any corpus file.
  - `u16 0100`, `u32` unix timestamp, `u16 unk` (0..14, not the PIO count), `u32 ncomps`.
- Comp: cstr name, `i32 -1`, `u8 cls` (1 = PIO, else 0), cstr type, `u8 0`, `i32 -1`, `u8 3`, `u32 len` + config (non-`#OFF` fields only) + `00`, `u16 n` x (`u16 len` + element name + `00`, `i32` logical-primitive index or -1), properties.
- Properties (comps and signals): `u32 n` x (`u16 type`, `u32 len` + name, `u8 1`, value). type 2 = u8, 3 = i32, 5 = `u32 len` + string.
- Signals: `u32 n` x (cstr name, `u32 id`, `u8 0, u8 1, u8 2`, `u32 npins` x (`u32 comp`, `i32 7FFFFFFF` x 2, cstr pin, `u32 index`), `u32 0`, properties).
  - Signal properties seen: `TW_IS_CONST_SIG`, `PAR_CLOCKSIGNAL`, `pclk_id`, `eclk_id`, `bridge2edge_clock`.
- External pins: `u16 n` x (`u32 comp`, cstr pin), then n x (cstr name, `u16 flags`); `u32 0`; `u32` (differs run to run; unknown); `char[64]` = `"//"` + zeros; `u32 0`.
- Logical hierarchy: `u16 n` x (`u32 len` + name, `i32 parent`, `u32 flags` (0 or 0x80000000), `u16 nchild` x `u32 child`).
- Routes: `u32 n` x (`u32 narcs`, `u16 signal index`, `u32 len` + space-separated SOURCE wires, `u32 len` + SINK wires). Arc i = source[i] -> sink[i]; together a tree from the driver pin wire to every load pin wire.
- Placement trailer: ncomps x (`i32 x`, `i32 y`, `u8 placed`).

Unknown fields (`unk_*` in the parse) are constant across all 2779 files except `hdr_u16` and the post-ext `u32`; none of them is used to place or route anything.

### Validation (2779 MachXO2 targets)

- Every file parses to EOF; arc counts match both string lists in every route.
- 11968/11968 ncdread comps present in the macro; 0 config differences (ncdread fields minus `#OFF` == macro config).
- 44574/44574 ncdread pin -> net pairs present as signal pins; 19498/19498 nets routed; 127622 arcs.
- `strings` view (issue #105 example) is the route strings section; the parser returns the same wires plus the source/sink pairing.

## Coordinates

- Wire names are `R<dr>C<dc>_<wire>`, relative to the **reference comp's tile** (`Using component <X> as the reference component.` in the ncd2nmc log).
- Placement trailer: comp 0 absolute, the rest relative to comp 0; `y = (max_row - row) * 14 + slot`, `x = col` (Diamond column). `max_row` from `device-db/devices.json` (12 for the 1200).
  - Checked against ncdread for 9960 slices + pads: 0 row mismatches; slices also match column and slot (slot = slice letter).
  - Pad columns vs iodb (0-based graph col): top/bottom `+1` (slot == PIO letter), left `0` (slot reversed: A=3, B=2, D=0), right `+2` (slot reversed). Counts in `checks.pio_dcol_vs_iodb`.
- Anchor used: majority of slice-pin wires (`R<dr>C<dc>_Q2_SLICE` on a net whose pin is SLICE x `Q1` at ncdread site) -> `site - (dr, dc)`; falls back to the placement trailer when a design has no slice pins (6 targets).
  - Agrees with the placement-trailer anchor in 2771/2773 voted targets. `dcma`, `eclkbridgecs`: ref comp is DCMA / ECLKBRIDGECS and its trailer tile is one column right of the routing anchor (slice pins unanimous).
  - `re_cfgspi_adc`, `re_ident_adc`: 43 votes vs 1 + 1 stray at +-1 column (a pin wire name repeated in a neighbour tile); majority used.
- Diamond column -> prjtrellis routing-graph column: `col - 1` (`devices.json` `col_bias`). Diamond row = graph row. Verified: every Diamond slice site lands on a decoded `PLC` tile (3673/3673 MODE fields compared, 0 tile errors) and `R9C11A` <-> config tile `R9C11:PLC`.

## Globals

- Global clock nets are included by default, with the whole tree: `JCLKOP_PLL -> JLPLLCLK -> VPRXCLKI -> CLKI_DCC -> CLKO_DCC -> VPRX -> HPSX -> CLKI#T_DCC -> CLKO#T_DCC -> VPTX -> HPBX -> CLK#`.
- 1099 nets carry `PAR_CLOCKSIGNAL`; all 1099 routed.
- prjtrellis names these with `G_` / `BRANCH_` / `D_` prefixes and different home tiles; 6678 Diamond wires resolve after adding `G_`, the spine/branch wires (VPRX/HPSX/VPTX/HPBX, ~1100 each) do not resolve at their Diamond tile.
- Before #109 the lift dropped global names (`gkey()` returned None): 2192 decoded arcs on Diamond clock nets dropped -> 1096 split clock nets. Fixed, see "Global clock tree (#109)".

## Corpus layout + rerun

```
corpus/machxo2/diamond-fuzz/<target>/     (gitignored)
  ncdread.txt ncdread.log io_keep.txt routing.nmc routing.ext ncd2nmc.log
  oracle.json      comps (site, tile, slot, config, pins, prims, props), nets (pins, props, arcs, wires; absolute), checks, warnings
  decoded.config   pluribus native decode of impl1/fuzz_impl1.bit
  compare.json     per-site fields, pip / net / gkey verdicts
corpus/machxo2/diamond-fuzz/_batch_summary.json, _compare_summary.json
```

```
python3.15t scripts/machxo2_diamond_oracle.py   [--workers 16] [--only T ...] [--force]   # ~85 s
python3.15t scripts/machxo2_oracle_compare.py   [--workers 12] [--only T ...]             # ~80 s
python3     scripts/machxo2_fuzz_dictionary.py                                            # docs/lattice/machxo2/machxo2-fuzz-dictionary.md
```

- Logs: `tmp/logs/machxo2_diamond_oracle.log`, `tmp/logs/machxo2_oracle_compare.log`.
- Oracle is resumable: a target is skipped while its `oracle.json` is newer than the NCD and has the current `schema_version`.
- Host guard: `scripts/heavy_guard.py`; one heavy batch at a time (`tmp/heavy.lock`), each worker waits for >= `PLURIBUS_MIN_AVAILABLE_GB` available RAM (#111). Covers the oracle and the compare.
- Tool timeout 2.5 s per call: worst observed 0.80 s (16 workers, 3 full runs) x3.

## Batch result

- 3386 target dirs: 2779 MachXO2 processed OK, 403 have no `impl1/*.ncd` (failed builds), 204 ECP5 (`sedga_*`, LFE5U-12/25/45/85F) skipped by device (header of the NCD) — ncdread alone exceeds 1 s on the 85F.
- 0 failures. Warnings: 29 `route_multi_driver` (a sink with two source arcs: edge turnaround pairs such as `H02E0501 -> H02W0500` beside an ordinary pip into the same wire), 2 `anchor_relplace_differs`, 2 `anchor_minority_votes` (above).

## Comparison: definitions

- MATCH: same fact in both. MISMATCH: both have it, values differ (pips: Diamond's sink is driven by a different decoded pip; nets: split across lift classes or merged with another Diamond net).
- LIFT_MISSING: Diamond has it, pluribus does not. ORACLE_ONLY: Diamond has it but it is outside what pluribus models or names (wire absent from the routing graph, pad internals, hard-IP fixed conns). LIFT_ONLY: decoded config arc not on any Diamond route.
- Pip kinds come from bits.db: configurable with bits, configurable with no bits (mux default, never written to a `.config`), fixed.

## Normalisation applied to Diamond wire names (counts = wire lookups)

- `col - 1` (above), always.
- `X_SLICE` -> `X` for DSU lookup: 21024 (the lifter's own `remap()` does the same).
- `G_` prefix: 6678; `BRANCH_`: 2.
- Non-canonical span segment -> hop alias at the same tile: `V02N0400@R1` -> `N1_V02N0401` (2644), `V06N..02` -> `N1_V06N..03` (645), `H06E..02/04 -> ..03` (63), `H06W..02` (14), `V02S`/`V06S` (21). Diamond names a span truncated by the die edge by the segment on its own tile; prjtrellis only has the canonical segment.
- Unresolved after all of the above: 1048 left/right-edge PIO wires named at Diamond C0 / C23 (graph col -1 / 22, off the grid; the same name exists one column in: 120 left, 928 right), the global spine/branch, PIO/IOLOGIC internals.

## Results (2779 targets)

Sites (SLICE comps, `site_field_verdicts`):

| field | MATCH | other |
|---|---|---|
| MODE | 3673 | |
| K0/K1 INIT (decoded; absent word = bits.db default 0xFFFF) | 7346 | |
| lifted LUT4 INIT (non-constant) | 2850 | |
| REGMODE, GSR, CEMUX, CLKMUX, SRMODE, LSRONMUX (decoded, bits.db default aware) | 2939 each | |
| LSRMUX | 30 | |
| CCU2 INJECT1_0/1 | 72 | |
| REG0/1 REGSET, SD (decoded) | 2996 each | |
| lifted FF sd / gsr / ce / lsr | 2996 each | |
| lifted FF regset | 2990 | **6 MISMATCH** |
| lifted FF clk net | 1135 | 1861 ORACLE_ONLY (Diamond clock net split in the lift: globals) |

Pips (Diamond route arcs + decoded arcs):

| verdict | count | detail |
|---|---|---|
| MATCH | 80532 | 39167 decoded pips; 19584 fixed conns joined in the lift DSU; 1476 `X_SLICE` pin pairs; 1476 `F->DI` (lifter models via `ff_d_source`) |
| MISMATCH | 0 | no Diamond sink driven by a different decoded pip |
| LIFT_MISSING | 2990 | 1908 `JDI*->JQ#` pad-input pips not in the .config; 1074 PLL `CLKINTFB->CLKFB` (no-bits mux, not unioned); 8 PLL fixed conns |
| ORACLE_ONLY | 44100 | 25116 hard-IP fixed conns outside the lift DSU (EBR `JDOA->JF`, pad `JA->JPADDO`, PLL, DCC); 10239 wire not in graph (global spine/branch, right-edge pads); 4858 arc not in graph (DCC `CLKI->CLKO`, `JDIA->JREFCLK`, N/S turnarounds); 3026 pad internals |
| LIFT_ONLY | 6639 | 6635 global-clock names (prjtrellis `G_`/`BRANCH_` arcs, e.g. every `G_CLKI#T_DCC->G_CLKO#T_DCC`); **4 fabric**: PLL `CLKI -> JCLKOP/JCLKOS*` in the `pll_outdivider_mux*2_refclk` targets |

Nets (19498): 17641 MATCH, 1792 MISMATCH, 51 LIFT_MISSING (DPRAM-internal `u0/WD*_INT` nets + `pllrefcs` ref mux output), 14 ORACLE_ONLY (IOLOGIC-only nets).

- MISMATCH causes: 1096 global clock tree (`global_drop`); 680 top-edge V06 span (`vspan_offdie_over2_walkback`, below); 8 PLL feedback fixed conns; 4 left-edge H06 stub (`left_stub_drop`); 2 DCC/DCM output; 2 merges in `pll_outdivider_muxa2_refclk` (`clk_c` fused with `clkop_w`: `OUTDIVIDER_MUXA2=REFCLK`, the decoded arc `CLKI_PLL -> JCLKOP_PLL` is a real PLL bypass, Diamond routes through the PLL bel as two nets).
- MISMATCH nets not involving a global clock, PLL, DCC or DCM: only the 680 + 4 above.

## gkey() workarounds vs Diamond

Method: for every decoded arc endpoint, `gkey_branch()` (mirrors `gkey()`'s conditions) names the path taken. AGREE = the rewritten key is a wire of the same Diamond net as the arc's other end. DISAGREE = rewritten key on a different Diamond net, or arc dropped while Diamond routes it, or rewritten key unused by Diamond and the net splits in the lift.

| branch | AGREE | DISAGREE | INCONCLUSIVE | Diamond evidence |
|---|---|---|---|---|
| V-span top/bottom edge flip (`vspan_edge_flip`) | 2660 | 0 | 0 | Diamond routes `V02N0400@R1 -> V02S0401@R1` (2644 arcs): the N span at the top turns into the S span one row in, exactly the flip |
| right-edge H flip (`h_right_flip`) | 80 | 0 | 0 | Diamond `H02E0500 -> H02W0501` and `H02E0601 -> H02W0602` at C22 (80) |
| left-edge H flip (`h_left_flip`) | 24 | 0 | 0 | Diamond `H02E0501 -> H02W0500` at C1 (24) |
| V-span off-die, overshoot 1 (`vspan_offdie_flip`) | 4 | 0 | 0 | |
| V-span off-die, overshoot 2 -> walk-back | 0 | **681** | 0 | Diamond: `N3_V06N0103` from row 1 is `V06N0100@R1`, which turns into `V06S0103@R3` (675 arcs). The walk-back key `V06N0103@R0` is on no Diamond route; 680 nets split (EBR clock nets `dp8kc_*`, `re_ebr_*`, ...) |
| left-edge stub drop (`left_stub_drop`) | 0 | **4** | 0 | `W3_H06W0303` at R2C2 is dropped; Diamond routes it as `H06W0301@C2 -> H06E0304@C2` (turnaround) on `out0_c` of `efb_i2c2_spi*`; net splits |
| H06E right-edge mirror, right stub drop | - | - | - | not exercised by the 2779-target corpus; removed in #119 (below) |
| global names (`global_drop`), before #109 | 0 | 2192 | 3337 | Diamond routes the dropped arcs (clock trees); after #109: 1078 DISAGREE (G_TECLK 1077 + 1), rest keyed or unused |
| other unresolvable names (`unresolved_drop`) | 0 | 0 | 2 | |
| `_v02_alias` (identity) | - | - | - | V02S06xx/07xx used on 3666 tile-uses, never with the V02N mate at the same tile: no evidence either way |

- The two DISAGREE rows are splits (missing joins), not fusions; both are faults: 680 + 4 nets.
- **Headline, every non-match counted as a fault:** pips 80,532 / 134,261 matched (60.0%; 53,729 faults: 2,990 missing, 44,100 not modelled/named, 6,639 extra); nets 17,641 / 19,498 (90.5%; 1,857 faults); register-clock nets 1,135 / 2,996 (37.9%). "0 pip MISMATCH" only means no pip disagreed where both sides had it.
- Diamond's turnaround arcs give the missing rules directly: top edge `V06N{i}00@R1 -> V06S{i}03@R3`; left edge `H06W{i}01@C2 -> H06E{i}04@C2` (the left edge is generalised in "H-span fold at the die edge").

## Global clock tree (#109)

Comparator changes (baseline re-measured under the new comparator, headline unchanged): `global_nets` per family (Diamond nets carrying a global wire; "intact" = lift MATCH and every global wire a DSU node, since an unmapped wire is invisible to the net verdict); Diamond global wires with no graph wire at their tile (`VPRX/HPSX/VPTX/HPBX`, centre-mux) resolve through `gkey()` of the `G_`/`BRANCH_` spelling (DSU only; pips stay `wire_not_in_graph`).

| category | before | after | faults before -> after |
|---|---|---|---|
| pips MATCH | 80,532 / 134,261 = 60.0% | 82,758 / 134,261 = 61.6% | 53,729 -> 51,503 |
| pips LIFT_MISSING / LIFT_ONLY / ORACLE_ONLY | 2,990 / 6,639 / 44,100 | 2,982 / 6,639 / 41,882 | none rose |
| nets MATCH | 18,325 / 19,498 = 94.0% | 19,424 / 19,498 = 99.6% | 1,173 -> 74 |
| nets MISMATCH (split / fused) | 1,108 (1,106 / 2) | 9 (5 / 4) | fused +2: `dcca` (below) |
| nets LIFT_MISSING / ORACLE_ONLY | 51 / 14 | 51 / 14 | unchanged |
| register-clock nets | 1,876 / 2,996 = 62.6% | 2,994 / 2,996 = 99.9% | 1,120 -> 2 |
| other site / gkey verdicts | | | identical (field-by-field summary diff) |

Family table (Diamond-routed clock trees, `global_families` / `global_nets`):

| family (dropped decoded arcs) | nets split before -> after | register clocks broken before -> after | intact Diamond nets before -> after |
|---|---|---|---|
| `G_JLPLLCLK#` (1080) | 1080 -> 0 | 1080 -> 0 | 0 -> 1079 / 1080 |
| `G_JTCDIVX#` (24) | 15 -> 0 | 36 -> 0 | 0 -> 8 / 8 |
| `G_JBCDIVX#` (3) | 3 -> 0 | 19 -> 0 | 0 -> 3 / 3 |
| `G_JPCLKT##` (7) | 5 -> 0 | 12 -> 0 | 0 -> 5 / 6 |
| `G_JECSOUT#_ECLKBRIDGECS` (4) | 1 -> 1 | 1 -> 1 | 0 -> 0 / 1 (`eclkbridgecs`: ECLKSYNC internals not unioned) |
| `G_EBRG#CLK#` (2), `G_ECLKCIB[TB]#` (2), `G_CLK#_#_ECLKBRIDGECS` | 0 | 0 | 0 -> 1 / 1 each |
| `G_TECLK#` (1077) | 0 | 0 | not keyed |
| `G_VPTX##00` idx 1-7 (3330) | 0 | 0 | not keyed |
| spine (VPRX/HPSX/VPTX0000/HPBX0000), DCC | | | 0 -> 1095-1096 / 1098-1099 |

- Keying one family at a time changes nothing: the arcs are links in one chain (`JCLKOP_PLL -> JLPLLCLK -> VPRXCLKI -> DCC -> VPRX -> HPSX -> DCC(T) -> VPTX -> HPBX -> CLK`), and the chain also needs the fixed conns and the DCC buffer. Subset run (1098 clock targets, 2026-10-24): fixed conns alone take register clocks 0 -> 1117/1119 because unmapped wires drop out of the net verdict; the `global_nets` "intact" column is the strict measure.
- `G_VPTX01xx-07xx`: keyed in round 2 (below); the "Diamond routes only index 0000" reading was a corpus artefact (one clock per design).
- `G_TECLK#` (1077 arcs): 1074 are `G_TECLK1 -> S1E1_CLKFB` in the PLL tile `GPLL_L0` (0,0): mux `S1E1_CLKFB` has `G_TECLK1 = F2B26 F2B27` beside `JCLKFB1 = F2B26` / `JCLKFB2 = F2B27` and two no-bit options, while Diamond routes `CLKINTFB -> CLKFB` (`u0_CLKINTFB_TO_CLKFB`) in all 1074 PLL targets. Treated as a decode ambiguity of that mux, not a clock. Keying TECLK fused 5 nets (subset run: nets MISMATCH 9 without, 14 with). The 3 real uses (`ECLKA` in `PIC_T0`, `oddrx*`) need the ECLKSYNC -> TECLK fixed conn chain; not applied.

Rules implemented (`lifters/machxo2_lift.py`):

1. gkey: `G_JLPLLCLK#`, `G_JTCDIVX#`, `G_JBCDIVX#`, `G_JPCLKT##`, `G_JECSOUT#_ECLKBRIDGECS`, `G_EBRG#CLK#`, `G_J?ECLKCIB[TB]#`, `G_CLK#_#_ECLKBRIDGECS` -> one node `(centre col, centre row, name)`. Diamond names all of them at the centre tile (R6C13) only; the same name appears in other tiles' bits.db (PLL tile, CIB) as the other end of the same chip-unique wire.
2. `apply_clock_fixed_conns`: device-DB `.fixed_conn`s that name a global (not the oscillator: its fixed fan-out to the PLL ref pins fused `pllrefcs` `GND_net` with `clk_c`), all tiles; other non-PLC fixed conns only between nodes already in the DSU; DCC `CLKIn -> CLKOn` (absent from the DB, Diamond routes it).
3. Not applied (no Diamond-route evidence in the corpus): `G_JRPLLCLK#`, `G_JTCDIV##`, `G_JBCDIV##`, `G_JSEL#_ECLKBRIDGECS`, `G_JSNETCIB*`, `G_HSBX/VSTX/VSRX`, `G_BECLK#`, `G_DDRCLKPOL/DQS*/INRD/PG/LVDS` (unkeyed names listed by `globalise_net` returning None on `LCMXO2-1200`).

Remaining faults:

- `dcca` (+2 fused nets): an explicit `DCCA` primitive is a net boundary in Diamond (`clk_c` | `clko_w`); an implicit DCC (every PLL / divider clock) is inside one net. The bitstream cannot tell them apart; the lift treats the DCC as a wire. Trade: -1,096 split clock nets for +2 fused in the one explicit-DCC target.
- Split: see round 2 (below) for what is left.
- Fused (known): `pll_outdivider_muxa2_refclk` 2.

### Round 2 (2026-12-15, specimens `corpus/machxo2/globals2`, `scripts/machxo2_globals2_gen.py`)

Specimens (Diamond, LCMXO2-1200): `clk1 clk2 clk3 clk5 clk8` (N pad clock domains = N spines), `noclk` (negative control), `ecs_sync`, `dcca_ce`, `pllrefcs_same`.

Decisions (evidence = the specimens, minimal pairs):
- Tap enable: `BRANCH_HPBX0n00 <- G_VPTX0n00` (n = 0-3) all share bit `PLC F9B45`. `noclk`: 0 tap tiles; `clk1`: 9 tap tiles, each with all four arcs on while only spine 0 has `CLK <- HPBX` consumers (51). The unused-spine arcs (576 `INCONCLUSIVE`) are implied by the shared bit, not routed; kept in the lift (electrically present). Same for spines 4-7 (`clk5`/`clk8`).
- Spines 1-7 are used by Diamond (`clk2`..`clk8`: spine k = k-th clock). A tap tile in a column that does not carry spine n (`ud_conns`) still drives its HPBX from the carrying column's VPTX (tile group col-2..col+1): `gkey` keys it there instead of dropping it (27 DISAGREE in `globals`, 96 in `globals2`).
- `BRANCH_HPBX0n00` for tile cols 1-2: the port takes the first carrier in col-2..col+1, which is edge column 0 (carries six spines). Diamond serves them from the interior carrier (carrier k serves tiles k-1..k+2): `clk5` spine 1 lost 100 FFs and `clk8` 100 FFs without it; `pll3dom` R1C2_JCLK1 hangs off carrier col 2. `_tap_carrier()` prefers an interior carrier.
- Pad A col 11 -> PLL `JREFCLK5` is a dedicated feed the DB lacks (1,083 designs; `db_overrides.DEVICE_LINKS`; `JQ0` stands in for the non-node `JDIA`). Fixes `clk_c` splits in every PLL design that reaches `REFCLK0` (`pll3dom`, `pll3dom_x`, `pllrefcs`).
- PLLREFCS `REFCLK0 -> CLKI_PLL` (fixed-conn chain, middle wires not nodes) is bridged only while `REFCLK1` is unused. `pllrefcs_same` (CLK1 on the same pad) still has the `REFCLK1 <- JREFCLK5` arc, so an instantiated cell is distinguishable; fixes `pll_outdivider_mux{b,c,d}2_refclk`.
- ECLKSYNC `ECLKI -> JQ(4+n)`: NOT bridged. `ecs_sync` (ECLKBRIDGECS -> ECLKSYNCA -> FF) decodes bit-identically to `eclkbridgecs` (no cell, router passes through ECLKSYNC), yet Diamond splits the nets in the first and not in the second; `TECLKSYNCn.MODE=ECLKSYNCA` (`F4B43/F4B46`) is not set by an instantiated cell (`F4B46` = STOP=1 in `eclksynca_stop1`). Either choice fuses or splits one of them; bridging only for an `ECLKBRG` source added +2 fused (`ecs_sync`) for -1 split (`eclkbridgecs`). Same ambiguity as `dcca`/`dcca_ce` (explicit DCCA vs implicit DCC) and `clkdivc_*` (pad -> ECLKSYNC wires -> CLKDIVC).
- Comparator: `VPTX>HPBX` Diamond pips now match the tap arc in either neighbouring PLC (they were `wire_not_in_graph`); config arcs of another device's prefix (`2000_N7_...`) are not scored as gkey rows.

Before/after (HEAD 935fc0ebd vs this branch, same corpus copies, `scripts/machxo2_globals2_report.py`, 2 workers; two HEAD runs identical):

| set (targets) | nets MATCH | nets MISMATCH split / fused | LIFT_MISSING / ORACLE_ONLY | reg clk MATCH / ORACLE_ONLY | gkey DISAGREE | pips MATCH / LIFT_ONLY / ORACLE_ONLY |
|---|---|---|---|---|---|---|
| globals (9) | 3217 -> 3219 | 2/0 -> 0/0 | 0 / 0 | 3103 -> 3105 / 2 -> 0 | 27 -> 0 | 25481 -> 25682 / 473 -> 272 / 5184 -> 4983 |
| globals2 (9, new) | 1965 -> 1968 | 3/2 -> 0/2 | 1 -> 1 | 1707 -> 1908 / 201 -> 0 | 98 -> 0 | 12552 -> 12713 / 376 -> 215 / 2982 -> 2821 |
| constructs (208) | 5359 | 1/0 | unchanged | 1172 | 0 | 27379 -> 27424 / 158 -> 113 / 8652 -> 8607 |
| coverage (54) | 3058 | 2/0 | unchanged | 2004 | 0 | 21866 -> 22582 / 1654 -> 938 / 6489 -> 5773 |
| coverage2 (34) | 1725 | 0/0 | 47 / 16 | 1084 | 0 | 11637 -> 12130 / 1265 -> 772 / 4164 -> 3671 |
| old sample (26) | 128 -> 132 | 8/4 -> 3/4 | 5 -> 5 | 20 -> 21 / 2 -> 1 | 2 -> 0 | 589 -> 610 / 79 -> 58 / 398 -> 377 |

- Pip deltas are mostly the comparator change (VPTX>HPBX alias); lift-side deltas are the net / register-clock / DISAGREE rows.
- Remaining in this scope: `eclkbridgecs` + `clkdivc_div2/div4p0` split (ECLKSYNC, undecidable), `dcca` / `dcca_ce` / `pll_outdivider_muxa2_refclk` fused (explicit cell vs implicit, undecidable; muxa2 additionally the PLL bypass arc `JCLKOP_PLL <- CLKI_PLL`), `pllrefcs` / `pllrefcs_same` output net LIFT_MISSING (cell output wires are not nodes), 1 register clock (`eclkbridgecs`).

- Hard-IP fixed conns outside the DSU (step 4): union of ALL non-PLC fixed conns: pips MATCH 106,266 (79.1%) but nets MISMATCH 4,163 (fusions). Propagating from one DSU end (any hard-IP name): MISMATCH 121. Propagating only ECLK names: 26 (`eclksynca*`, `iddrx*`, `oddrx*` fuse: ECLKSYNC is a primitive boundary like the DCC). Rejected; 41,882 pips remain ORACLE_ONLY.
- Hantek V02 (`run_pipeline.py`, sibling worktree, same board): 2,611 LUTs, 1,112 FFs unchanged; load-time nets 4,233 -> 4,085; clock domains 38 -> 11 (HPBX taps fragments of the same 3 primary clocks; 558 / 359 / 195 FFs per clock both runs). Report ranks renamed (`spec_clk_1` -> `spec_clk_4`).
- `lifter_equiv_corpus.py`: 459 equivalent, 0 not equivalent, 204 error (ECP5 `sedga_*`), same as before.

### Round 3 (2026-12-15): clock hard-IP records (#204, #109)

Evidence used: old fuzz targets (`tsall_*`, `start_inst`, `dcca`, `dcma`, `eclksynca*`, `eclkbridgecs`, `pllrefcs`, `clkfbbufa`, `iddrx*`/`oddrx*`) and `globals2` (`ecs_sync`, `dcca_ce`, `pllrefcs_same`). No new Diamond builds. Code: `lifters/machxo2_clkprim.py`, `verilog.emit_clkprims`, scorer `HIP.<t>.present` (`machxo2_oracle_fields.clkprim_fields`).

Decisions (config that marks the cell used):
- TSALL: `TSALL.MODE=TSALL` (CFG0 `F5B10`); `1` and `INV` share `F5B12`. Tied 0 (`tsall_inst`, `tsall_const0`): bits identical to no cell -> UNDECIDABLE.
- START: arc with sink `JCLK0` in the CIB_CFG0 tile (`JSTARTCLK_START <- JCLK0`). 1 of 184 CFG0 designs has it (`start_inst`). Caveat: `JTCCLKI_EFB` also names `JCLK0` of a CFG0 tile; no EFB TC-clock design in the corpus.
- DCCA: `DCC<n>.MODE=DCCA` (CENTER4 `F27B0`...). Decoded for `dcca_ce` (CE = pad). CE tied 1 (`dcca`): MODE clear, only the global spine arcs -> UNDECIDABLE. CE net has no device-DB fixed conn: not lifted.
- DCMA: `DCM<n>.MODE=DCMA` (CENTER4 `F28B0/1`), no specimen sets it; `dcma` (SEL tied 0) -> UNDECIDABLE.
- ECLKSYNCA: `T|BECLKSYNC<n>.MODE` (set only for STOP=1) or ECLKI mux routed from `JINECK<n>` (pad). STOP=0 and the oddrx/iddrx/eclksynca cells are decided by the JINECK route. ECLKI routed from `JECLKBRG<n>` (bridge) is identical with and without the cell: `ecs_sync` == `eclkbridgecs`, no ECLKSYNC record -> UNDECIDABLE. Minimal equivalent netlist = the ECLKBRIDGECS alone.
- ECLKBRIDGECS: output wire `G_JECSOUT<n>_ECLKBRIDGECS` is the source of a routed arc. SEL assumed 0 (no CIB route).
- PLLREFCS: GPLL `REFCLK1` mux routed (`pllrefcs`, `pllrefcs_same`; absent in single-ref PLL designs). CLK1 lifted only when it is the same source as CLK0; SEL assumed 0.
- CLKFBBUFA: source `CLKFBBUF<n>` of a `PLLCLKFB` mux (`clkfbbufa`); `Z` drives the PLL `CLKFB`, `A` = PLL CLKOP.
- DCC MODE bits: the 1200 decodes them in CENTER4 (`DCC0.MODE=DCCA` in `dcca_ce`). CENTER5 / CENTER_B carry no `.config_enum` in the DB (the `CENTERB` bits.db is another device's tile type), so the second set of DCC sites has no decodable MODE bit; no specimen drives them.
- Netlist limit: the lift has no node between a cell's input and output, so DCC / ECLKSYNC outputs are fused with their input net; the instance is emitted with the output on a local wire. A rebuild keeps the cell only where Diamond does not prune it.
- Net boundaries added in the lift (#205, #109), each traced to a cell whose DB pass-through fused two Diamond nets:
  - ECLKSYNCA cell cut (MODE bit set, or its `G_<T|B>ECLK<n>` bus read by a gearing IOLOGIC): the `JECLKO<n>_ECLKSYNC <- ECLKI<n>_ECLKSYNC` fixed conn is skipped; `G_BECLK<n>` joins the center families (as `G_TECLK<n>`). A pad-fed ECLKI reaching only fabric (`eclksynca`, STOP=0) is bit-identical to the router pass-through (`dp8kc_vnd_9`, `bt_0`, `clkdivc_*`): stays fused, undecidable. Bridge-fed STOP=0 likewise.
  - Gearing IOLOGIC `ECLK<L>` mux at its bit-less default (`G_xECLK0`): unioned as a fixed link, so the ECLK pin and `ECLKA_<T|B>IOLOGIC` land on the ECLKSYNC output net.
  - PLLREFCS in use (REFCLK1 routed): `PLLCSOUT_PLLREFCS`~`CLKI_PLL` is its own net; PLL CLKI pin takes it. `REFCLK<n> <- JREFCLK0` fixed conns (default mux input) are skipped where a decoded arc sets the mux.
  - `OUTDIVIDER_MUX<A-D>2=REFCLK` arc `CLKI_PLL -> JCLKO*_PLL` is inside the PLL bel: not unioned; scored MATCH (`pll_outdivider_refclk_param`) only when the Diamond PLL comp config carries the same `OUTDIVIDER_MUX<n>2=REFCLK`.
  - PLL outputs with no routed global (`G_J<L|R>PLLCLK<n>`) take the net of the `JF<n>` fixed conn; `CLKFBBUFA` pin wires `JA<n>_CLKFBBUF` / `Z<n>_CLKFBBUF` are indexed from the lifted cell (#204).
  - Pad <-> `*_EFB` port fixed conns (SPI/I2C pads) are not unioned without EFB config; one EFB port hubbed pad O and T of an unrelated bidir pad (`both_B`).
  - Scoring: gearing `TXD/RXD/ECLK` pin wires, `ECLKI<n>_ECLKSYNC` and `JGSR_GSR` are registered in `cell_pin_index` (fixed pips vs the lifted pin net).
- `UNDECIDABLE` is its own verdict column, not MATCH and not a fault count rise; a LIFT_MISSING for the same cell would hide a real gap.

### Round 4 (2026-12-15): unloaded clock-tree arcs, HSSX hop (#109)

Evidence: existing corpus only (`globals2/clk1`, `clk2`, `clk5`, `noclk`; full gate), no new Diamond builds. Gate `b11-prune` vs `batch11-20261215`.

Unloaded arcs:
- Bits: `CLKO[0-3]T_DCC` share `CIB_EBR0 F26B30`, `CLKO[0-3]B_DCC` share `F26B31` (4-7: `F26B33` / `F27B33`); `BRANCH_HPBX0n00 <- G_VPTX0n00` share PLC `F9B45`. One enable decodes all indices; Diamond reports only routed ones.
- Decision (supersedes the round-2 "kept as arcs"): an arc into `CLKO*_DCC` / `VPTX*` / `HPBX*` whose downstream (decoded arcs + fixed clock links) reaches no arc into a non-tree wire is not emitted. `MachXO2Lift.prune_unloaded_clock_arcs`, run first in `recover_netlist`; arcs move to `pc.unloaded_arcs` (nothing lost from `decoded.config`).
- Why not keep: the tap bit proves the buffer is powered, not that any net uses it; a netlist with a branch no cell reads is the same netlist. The oracle only knows routed branches, so these were the 5,610 `LIFT_ONLY` rows plus the VPTX `INCONCLUSIVE` gkey rows (`global_drop:INCONCLUSIVE` 8,598 -> 13 across sets).
- Result: pips `LIFT_ONLY` 5,610 DCC rows -> 0; remaining `LIFT_ONLY` 4 (`CLKI_PLL>JCLKO*_PLL`, not this class). No MATCH lost, nets / register clocks / sites identical in every set.
- Caveat: a Diamond-routed branch the lift cannot see a load for (unmodelled sink) would lose its arc; none in 3,117 designs (a lost VPTX>HPBX MATCH would show as `ORACLE_ONLY`).

HSSX hop (LCMXO2-1200):
- Diamond routes `VSRX0k00 -> HSSX0k00 -> VSTX0200/0300`; `HSSX` is in no DB tile. 32 stubs observed: one per (spine, left/right, top/bottom); Diamond column per spine (left, right) `0:(8,18) 1:(7,18) 2:(7,17) 3:(7,17)`, `k+4` same; rows 6 and 11 (centre row, max_row-1). A stub feeds every VSTX of its quarter (left = col <= centre col, top = row < centre row).
- Lift: `gkey` keys `G_HSSX0k00` at the stub tile; `apply_clock_bridges` adds `(VSRX, HSSX)` and `(HSSX, VSRX)` to `clock_pairs` only (no DSU union, so net membership cannot change); the scorer checks the quarter with `hssx_serves` for the `HSSX>VSTX` pip because VSTX folds to the spine node.
- Result: `VSRX>HSSX` 290 -> MATCH 290, `HSSX>VSTX` 608 -> 607 MATCH + 1 `ORACLE_ONLY` (left-edge column VSTX1000 / extra edge wires, not keyed).

Before/after (`--diff`, same corpus, all 8 sets): ALL pips 260,554 / 268,858 = 96.91% -> 261,451 / 263,248 = 99.32%; nets 35,399 / 35,441, register-clock 12,558 / 12,563 and every site column identical.

## Lifter fixes from the oracle (2026-10-23, 2779 targets)

One commit each; `scripts/machxo2_oracle_compare.py` rerun after each. Fault = every non-MATCH verdict.

| category | before | after | faults before -> after |
|---|---|---|---|
| pips | 80,532 / 134,261 = 60.0% | 80,532 / 134,261 = 60.0% | 53,729 -> 53,729 (every pip verdict unchanged) |
| nets | 17,641 / 19,498 = 90.5% | 18,325 / 19,498 = 94.0% | 1,857 -> 1,173 |
| register clock nets | 1,135 / 2,996 = 37.9% | 1,876 / 2,996 = 62.6% | 1,861 -> 1,120 |
| FF regset | 2,990 / 2,996 | 2,996 / 2,996 | 6 -> 0 |
| FF srmode (new check) | not checked | 2,996 / 2,996 | 0 |
| gkey `vspan_offdie_over2_walkback` | 0 AGREE / 681 DISAGREE | 681 AGREE / 0 | 681 -> 0 |
| gkey `left_stub_drop` | 0 AGREE / 4 DISAGREE | 4 AGREE / 0 | 4 -> 0 |

- Field-by-field summary diff: only the rows above change; every other site/pip/gkey count is identical (no MATCH lost, no fault category rose).
- Net MISMATCH 1,792 -> 1,108 = 1,096 global clock + 8 PLL feedback + 2 DCC/DCM + 2 `pll_outdivider_muxa2_refclk`.
- Fixes:
  1. FF REGSET: missing `REG*.REGSET` = bits.db default (`SET`), read via `plc_enum_defaults()`; was hardcoded `RESET`. ECP5 (`ecp5_lift.py:502`) has the same hardcoded `RESET` while ECP5 `bits.db` also defaults `SET`; not changed (no ECP5 SET register evidence run).
  2. SRMODE: tile enum `LSR{slice}.SRMODE`, `ASYNC` | `LSR_OVER_CE`. Diamond config strings equal the bits.db option names (corpus: 2,905 `ASYNC`, 34 `LSR_OVER_CE`); lifted FF `srmode` matches 2,996/2,996. `RFF` model is async for `ASYNC`.
  3. gkey V-span off-die by 2 rows: key = opposite-letter span, same index+segment, 2 rows inward (top row 1: `N3_V06N{i}03` -> `V06S{i}03@R3`, `N3_V06S0103` -> `V06N0103@R3`; bottom row 11: `S3_V06N0103` -> `V06S0103@R9`). Arcs: 674 + 5 + 1 + 1 over `dp8kc_*`, `re_ebr_*`, `fifo8kb_x18`, `pic_b0_hiio_hstl18_i`.
  4. Left stub: `W3_H06W{i}03` at col 2 (1 col off die) = `H06E{i}03` at col 0 (Diamond `H06W0301@C2 -> H06E0304@C2`); 4 arcs in `efb_i2c2_spi*`.
- Hantek V02 (`run_pipeline.py`, per commit): REGSET and SRMODE commits leave `2611/1280 LUTs, 1108 FFs, 4341 nets`; V-span rule -> 4274 nets (67 split nets rejoined); left-stub rule -> 1112 FFs, 4262 nets. The 4 new FFs (`ff_r3c2_A0`, `r3c2_B0`, `r5c2_A1`, `r8c2_C0`) are registers whose Q previously fell on the dropped stub and was treated as unused.
- V02 register modes after the fix: 34 registers are `REGSET=SET` (were all lifted RESET); 871 RESET/ASYNC, 207 RESET/LSR_OVER_CE.
- `lifter_equiv_corpus.py` before and after each fix: 459 equivalent, 0 not equivalent, 204 error (ECP5 `sedga_*`, unchanged).

## gkey edge rules vs Diamond, 3041 targets (#119, 2026-10-24)

Set: 2779 old fuzz targets + 208 construct builds + 54 coverage designs (docs/lattice/machxo2/machxo2-coverage-designs.md). Driver: `scripts/machxo2_oracle_all.py`; hit counter: `scripts/machxo2_gkey_hits.py`. Fault = every non-MATCH verdict (absent registers counted).

Removed (DISAGREE in every exercised case, 0 AGREE): `h06e_right_mirror` 187, `right_stub_drop` 71, `h06w_left_mirror` 87. No replacement.

Kept after one-at-a-time removal on the full set (each removal raises a fault category; pips identical in all runs):

| rule removed | nets MISMATCH (kept: 1819) | register clock MATCH (kept: 2311) |
|---|---|---|
| `h_right_flip` | 2296 (+477) | 2171 (-140) |
| `h_left_flip` | 1977 (+158) | 2311 |
| `left_stub_drop` | 1838 (+19) | 2311 (register faults 3861, unchanged) |

Headline, before -> after removing the three rules:

| category | before | after |
|---|---|---|
| pips | 127,641 / 205,928 = 61.98% (missing 4,252 + 63,631 not modelled; extra 10,404; wrong 0) | identical |
| nets | 25,992 / 27,918 = 93.10% (MISMATCH 1,861; LIFT_MISSING 51; ORACLE_ONLY 14) | 26,034 / 27,918 = 93.25% (MISMATCH 1,819) |
| register-clock | 2,311 / 6,172 = 37.44% (clock ORACLE_ONLY 3,830; register absent from lift 31) | 2,311 / 6,172 = 37.44% (3,855; absent 6) |

- Per set: old corpus identical (nets 18,325 / 19,498, register-clock 1,876 / 2,996); constructs nets identical (5,123 / 5,360); coverage nets 2,544 -> 2,586 / 3,060 (83.1% -> 84.5%).
- Register-clock: 25 registers move from absent to present with a global-clock-tree miss (#109); total register faults 3,861 -> 3,861.
- Pips do not move: `gkey()` affects net unions, not the arc comparison.
- `gkey_branch()` now labels off-die E/W names without a rule `walkback_hstub` (generic walk-back); H06 names no longer count under `h_right_flip` / `h_left_flip`.

- The ablation rows above and the per-rule hit table below describe the rules as they were at #119. `h_right_flip`, `h_left_flip`, `left_stub_drop` and the generic `walkback_hstub` are replaced by one fold rule ("H-span fold at the die edge"); no rule name from this section exists in the code.

Hantek images (two real third-party designs), `machxo2_gkey_hits.py`, distinct tile-wires per rule, before removal:

| rule | V02 | V4 | V07 |
|---|---|---|---|
| `h06e_right_mirror` | 5 | 5 | 7 |
| `right_stub_drop` | 28 | 35 | 34 |
| `h06w_left_mirror` | 9 | 2 | 8 |
| `h_right_flip` | 25 | 40 | 20 |
| `h_left_flip` | 25 | 13 | 35 |
| `left_stub_drop` | 27 | 26 | 49 |

- Every rule fires on all three images (2-49 wires of ~29,000 per image), so none is specific to one image.
- Lift change after removal (counts are a change detector only): V02 nets 4262 -> 4249, FFs 1112 -> 1115, undriven nets 490 -> 479; V07 nets 4304 -> 4290, FFs 1093 -> 1101, LUTs 2636 -> 2637, undriven nets 528 -> 515. Gate loops / conflicts stay 0 (V02, V07). Not oracle-checked: the oracle set shows nets MISMATCH falling (1861 -> 1819) with no category rising, and the Hantek net decrease has the same sign.

## H-span fold at the die edge (2026-10-26)

A horizontal span folds at the die edge: wire D (E or W), segment k, at off-die column p is the SAME wire as the opposite-direction one (same index + segment) at the mirror column q = -1 - p (left) or 2*max_col + 1 - p (right). One rule in `gkey()` for H02 and H06, both edges, every off-die distance.

- Diamond evidence: `H06W{i}00@C1 -> H06E{i}03@C3` and `H06W{i}01@C1 -> H06E{i}04@C3` (left), `H06E{i}01 -> H06W{i}04`, `H06E{i}02 -> H06W{i}05` (right): a W wire starting at s returns as an E wire starting at -1-s.
- Mapping: `W3_H06W{i}03` at col c (c < 3) = `H06E{i}03` at col 2-c; `W3_H06E{i}03` at col c = `H06W{i}03` at col 2-c; `E3_H06E{i}03` at col max_col-j = `H06W{i}03` at col max_col-2+j.
- Verdicts (`gkey_branch` `h_fold_<span>_<L|R>`): AGREE 1,176, DISAGREE 0, INCONCLUSIVE 159 over constructs + coverage + globals (old corpus: no ref falls off-die in a way that changes a verdict). Replaced rules had 145 + 314 DISAGREE.
- Effect (4 sets, same designs before/after): constructs nets 5,123 -> 5,273 /5,360; coverage nets 2,667 -> 3,031 /3,060; coverage register D 1,755 -> 1,975; constructs register CE 1,140 -> 1,172. Old corpus unchanged. Pips unchanged (`gkey` only affects net unions).
- Real design (label V07, Diamond LCMXO2-1200 image): 88 undriven nets (55 "edge H06 turnaround", 33 "edge H06 stub arc dropped") gone; they fed 103 FF D pins and ~90 LUT inputs.

## Die-edge turnaround and ECLK bridge (#105, 2026-12-15)

- Diamond turnaround pip = two wire names, ONE node in the lift: `H06W seg s` -> `H06E seg s+3` (mirrored column), `V06N seg s` -> `V06S seg s+3` (mirrored row), V02/H02 likewise (s+1).
- Mirror of the tap segment (prjtrellis names only the tap: seg 3 for 06, seg 1 for 02) at tap position T, graph coordinates:
  - H: `-1-T` (left, T<0), `2*max_col+1-T` (right).
  - V: `1-T` (top, T<=0), `2*max_row-1-T` (bottom, T>=max_row).
- The old V overshoot-1 rule (opposite letter, same tile) only held for hop 3; V06 seg 1->4 / 2->5 pairs (Diamond rows 1->3, 11->9, 10->10) need the formula. Overshoot stays limited to 1 or 2.
- Compare: Diamond segments with an off-die tap are keyed through `gkey()` of the hop-prefixed tap name (`span_gkey_alias`); a turnaround pip is MATCH iff both ends key to one DSU class (`turnaround_same_node`), else ORACLE_ONLY `turnaround_different_node`.
- gkey verdicts for fabric branches look up the other end through its lift key, not only the raw graph key: all 13 coverage2 INCONCLUSIVE designs decided AGREE, 0 DISAGREE (INCONCLUSIVE was the comparator being unable to see an off-die Diamond wire).
- ECLK bridge (`ECLKI0 -> ECLKI0_ECLKSYNC -> JECLKO0_ECLKSYNC -> JQ4`, bottom/top centre): chain of device-DB fixed conns through wires no arc names. `apply_clock_fixed_conns` now closes fixed conns over a scratch graph and unions the members that are already DSU nodes. Fixes the `bt_0` / `edgeB_0` / `dp8kc_vnd_9` splits (the `V06S0200` wire in them was only the unmapped bystander) and the 2 FF d ORACLE_ONLY.
- `NORTHKEEP`/`SOUTHKEEP` etc. with a hop prefix are skipped like the unprefixed ones; without it the closure fused unrelated nets.
- Before/after tables: `scripts/machxo2_compare_diff.py`; specimens `corpus/machxo2/coverage3` (`machxo2_coverage_specimens.py --profile turn`).

## IOLOGIC pin wiring (#205, 2026-12-15)

- `IOLP.pin` (own headline, separate from `IOL.*`): each Diamond IOLOGIC pin net vs the lifted primitive's pin net (`iol_pins` in `scripts/machxo2_oracle_fields.py`); IOLDO/IOLTO pad sides not scored; a missing cell = a miss per pin.
- Specimens: `corpus/machxo2/coverage4` (`machxo2_iolpin_specimens.py`, 16): distinct net per lane for ODDRX2E/4B/71A (lane tables confirmed), slot-C ODDRX2E/IDDRX2E, IFS/OFS with fabric CE on all edges, input + output register in one slot (L/R/T/B).
- Fixed: L/R-edge IP/IN wires (`JF3 E1_JIND_RIOLOGIC` fixed_conn form was not parsed), slot-C gearing (lanes JD0..JD3 / JQ4..JQ7; slot B/D have no gearing mode in any PIC_*), input + output register in one slot (second cell `..._IOLOGIC<L>_IN`), fabric-CE / LSRIMUX evidence for an input register.
- Open faults scored: ECLK pin (`ECLK*` fixed conn from the edge-clock bridge: 0 arcs in the bitstream) ORACLE_ONLY on every gearing cell; ifsce_L `CLK` split = left-edge PCLK pad clock net (JINCK1 / JPCLKT31, #109) not IOLOGIC-specific.
- Scripts: `scripts/iolp_report.py` lists non-MATCH IOLP records from compare outputs.

## Secondary network (LCMXO2-1200, 2026-10-26)

Designs: `scripts/machxo2_globals_gen.py` -> `corpus/machxo2/globals/` (`hsctl`, `sec8`, `pll3dom`, `pll3dom_x`, `clk4pad`, `fanout`); build with `machxo2_construct_build.py --dir corpus/machxo2/globals`. The fuzz corpus never promotes a net to the secondary network (one clock, low-fanout control), so every CE / LSR sink of a high-fanout net was ORACLE_ONLY (1,270 of 1,424 FFs in the first 4 designs).

Diamond route, e.g. `ce`: pad -> ... -> `R11C13_JB5 -> R6C13_JSNETCIBB1 -> VSRX0000 -> R6C8_HSSX0000 -> R3C10_VSTX0200 -> R3C10_HSBX0000 -> R3C11_HSBX0001 -> CE` of columns C9..C12.

- Spines `G_VSRX0{0-7}00` and their CIB feeds `G_JSNETCIB*`: one node each at the centre tile (DB fixed conns `G_JSNETCIBB1 1200_S5_JB5` etc.; the `1200_` prefix is the density, stripped for this device).
- `VSTX0200` of column C is spine (C-10)%4, `VSTX0300` is spine 4+(C-10)%4 (Diamond columns, both row bands). Observed in `sec8` (all 8 spines promoted, 26 columns).
- `HSBX0000` / `HSBX0400` taps (one per tile, fed by the pip from VSTX) drive ONE group wire at Diamond column A = C+1; a group wire covers columns A-2..A+1. Track by C mod 4: 2 -> `0001`, 0 -> `0201`, 3 -> `0101`, 1 -> `0301` (and `0401`, `0601`, `0501`, `0701` for the 0400 tap, fabric-side). A tile sees one wire of each track: `A = 4*((C-a+2)//4)+a` with a = 3, 1, 0, 2.
- CE uses tracks 0001/0201, LSR uses 0101/0301 (spines 0,2 carry CE; 1,3 carry LSR; 4-7 feed routing via `HSBX0401..0701 -> H00L/H00R/V00T/V00B`).
- Not applied: PLC `.fixed_conn G_HSBX0301 G_HSBX0000` (tile-local; contradicts the group wires), `*KEEP` dummies (`G_VSTX0300_B2T <- SOUTHKEEP` tied two spines together).
- Result (globals, 8 designs): register CE 2,145/2,145 (was 154/1,424 on the first 4), LSR 1,785/2,145 (360 left = `pll3dom` `rst_c`, see below); nets 2,202/2,205.
- Unverified: bands/columns not exercised by any design (edge columns C1, C22-C23; rows 1 and 11), tracks 0401-0701 as data (Diamond promoted no data net in `fanout`).

## Centre muxes split across tiles, carry across tiles (2026-10-26)

- `G_VPRXCLKI0`: `G_JPCLKT21` = `F25B0` in CENTER6-type tile + `F0B0` in the next. prjtrellis decodes each tile alone and takes the last fitting option (`G_PCLKCIBVIQT0`, `G_JTCDIVX1`). `native_config.joint_center_muxes()` decodes chip-unique `G_` muxes listed in several CENTER tiles jointly: an option is selected iff its bits match in every tile that lists them; highest total bit count wins. MachXO2 only; `decode_chip_full(joint=False)` is the prjtrellis result. Diamond: `R6C13_JPCLKT21 -> R6C13_VPRXCLKI0` for pad clocks.
- Carry: `FCO` (slice D) -> `E1_HFIE0000` -> `FCI` (slice A of the next tile) welded only when both slices are CCU2 (Diamond `R5C18_FCO -> R5C19_HFIE0000 -> R5C19_FCI`).
- Together: constructs nets 5,317 -> 5,359 /5,360, register clock 1,035 -> 1,172 /1,172; old corpus unchanged.

## Gate (2026-10-26, `scripts/machxo2_gate.py`)

Serial run of the compare over old (2,779), constructs (208), coverage (54), globals (8). Fault = every non-MATCH.

| set | pips | nets | register clock | CE | LSR | D |
|---|---|---|---|---|---|---|
| old, before = after | 82,758 / 134,261 | 19,424 / 19,498 | 2,994 / 2,996 | 2,996 / 2,996 | 2,996 / 2,996 | 2,972 / 2,996 |
| constructs before | 27,243 / 38,815 | 5,123 / 5,360 | 435 / 1,172 | 1,140 / 1,172 | 1,124 / 1,172 | 1,171 / 1,172 |
| constructs after | 27,277 / 38,807 | 5,359 / 5,360 | 1,172 / 1,172 | 1,172 / 1,172 | 1,172 / 1,172 | 1,172 / 1,172 |
| coverage before | 20,023 / 32,852 | 2,667 / 3,060 | 1,998 / 1,998 | 1,998 / 1,998 | 1,998 / 1,998 | 1,755 / 1,998 |
| coverage after | 20,023 / 32,852 | 3,031 / 3,060 | 2,004 / 2,004 | 2,004 / 2,004 | 2,004 / 2,004 | 1,975 / 2,004 |
| globals (8 designs) after | 13,363 / 18,580 | 2,202 / 2,205 | 2,143 / 2,145 | 2,145 / 2,145 | 1,785 / 2,145 | 2,145 / 2,145 |

- Coverage denominators 1,998 -> 2,004: 6 registers were absent from the lift before (their Q fell on a dropped edge stub).
- Remaining net faults (old corpus, 74): 8 `dpr16x4c` `u0/WD*_INT`, 6 IDDR/ODDR pad nets, `dcca` x2, PLL refclk x5, `eclkbridgecs`, `clkfbbufa`, 43+ `iddrx*`/`ifs1p3*` bank pad nets. Constructs: 1 (`dcca`-class). Globals: `clk_c` x2 (PLL refclk), `rst_c` in `pll3dom` (pad wire `JPADDIC_PIO` becomes a stray DSU node through the CIB_CFG0 EFB<-pad fixed conn; the FFs themselves are on the right net).

## Other findings

- **Lifter FF REGSET default is inverted.** bits.db: `.config_enum SLICEA.REG0.REGSET SET` (absent from the .config = SET). `recover_netlist()` uses `senum.get("REG{j}.REGSET", "RESET")`. All 6 Diamond `REGSET=SET` registers in the corpus (`ff_*async_pre*` targets) lift as RESET; the decoded enum compare (default-aware) matches 2996/2996.
- `SRMODE` lives in tile enum `LSR{slice}.SRMODE` (default `LSR_OVER_CE`), not under `SLICEx`; the lifter does not model SRMODE.
- Pad input pip `JDIA -> JQ0` (top edge, bits.db `PIC_T0` `.mux S1_JQ0 / JDIA F2B9`): F2B9 is also the IOLOGIC-select bit of `JDIA <- INDDA_TIOLOGIC`, so the bypass routing Diamond uses never appears in a decoded `.config` (1908 arcs). The lifter covers it with `pad_fabric_node()`.
- Constant-1 LUTs (Diamond `H0=1`, 1149) have no INIT word in the .config: the PLC bits.db default is all ones.

## Spot checks (raw -> oracle.json -> lift)

1. `re_iostd_LVCMOS25D_FAILSAFE_d4` net `d_c` (SLICE_0.Q0 -> SLICE_0.D0 + pad `d`): ncdread pins `Q0`, `D0` on SLICE_0 @ `R9C11A`, `PADDO` on `d` @ pin 36. nmc route (ref `d`): `R-3C0_Q0_SLICE R-3C0_Q0 R-3C0_V01S0100 R-1C0_V02S0701 R-1C0_JA2 R0C0_JPADDOC ...`; anchor R12C11 -> `R9C11_Q0 -> R9C11_V01S0100 -> R11C11_V02S0701 -> R11C11_JA2 -> R12C11_JPADDOC`. Lift: decoded `R9C11:PLC arc: H00L0200 Q0`, `CIB_R11C11 arc: JA2 V02S0701`; all fabric wires in lift net `n2`; verdict MATCH. Pad wires `JPADDOC`, `PADDOC_PIO` ORACLE_ONLY.
2. `efb_i2c1_i2c2_spi_tc_ufm` net `wbdato_w_1` (EFB.WBDATO1 -> SLICE_0.C1 @ `R2C4D`): `R1C4_JWBDATO1_EFB -> R1C6_JF1 -> R2C6_V02S0101 -> R2C5_H02W0101 -> R2C4_C7 -> R2C4_C7_SLICE` (slice D input C1 = tile wire C7). Decoded arcs `S1_V02S0101 JF1`, `W1_H02W0101 V02S0101`, `C7 E1_H02W0101`; lift net `n11` for every fabric wire; MATCH.
3. `dp8kc_x1` net `clk_c` (pad 88 -> SLICE_0.CLK, EBR CLKA/CLKB): `R0C12_JDIA -> R1C12_JQ0 -> R1C13_H01E0001 -> R1C13_V06N0100 -> R3C13_V06S0103 -> R6C12_H02W0301 -> ...`. Lift: `JQ0`, `H01E0001` in `n4`; `V06S0103` onward in `n3`; `V06N0100@R1` (= config `N3_V06N0103` at row 1) walks back to `V06N0103@R0`, a key on no Diamond route -> MISMATCH (split). The walk-back DISAGREE above.

## Verified vs assumed

- Verified: nmc grammar (full corpus to EOF), arc direction (driver wire at the tree root in every net), anchor (slice-pin vote vs placement trailer), placement-trailer formula (9960 comps), Diamond `col - 1` = graph column, ncdread/nmc completeness, every count above.
- Assumed: meaning of the `unk_*` fields and the `hdr_u16`; that `pclk_id` / `PAR_CLOCKSIGNAL` mean primary clock; the segment-alias direction rule beyond the spans listed (only spans the corpus uses were exercised).
- Not covered: MachXO2 devices other than the 1200 (no corpus), ECP5 `.nmc` (204 targets skipped), timing.

- #204 PIO pairs: `corpus/machxo2/coverage5` (`machxo2_pio_pair_specimens.py`): LVCMOS33 NONE d8 on each re_edgehs_SSTL25_I window, pad 36 + partner 37 (NONE out / NONE in), low-voltage DRIVE 2/6/24, OPENDRAIN=ON DRIVE=16 at 3.3 V. Same-slot pairs are bit-identical to SSTL25_I / MIPI: scored BIT_IDENTICAL via `pio-identity` claims keyed on raw CRAM bits (`scripts/machxo2_pio_identity.py`, #233). Diamond reports DRIVE=8 for LVCMOS15/18/25/33 DRIVE=2/6 (default; no new bits); only LVCMOS12 keeps 2/6 (d2 bits = LVCMOS18 d4, BIT_IDENTICAL); LVCMOS33 DRIVE=24 has its own bits (MATCH); LVCMOS25 DRIVE=24 is emitted as OPENDRAIN=ON.
- #204 bank-bit test of the BIT_IDENTICAL IO_TYPE faults (`machxo2_pio_bank_diff.py`, `machxo2_pio_bank_bits.py --pair A B`, `machxo2_pio_group_diff.py`; full-CRAM diff of same-design twins, all non-CIB tiles): the bank bits (BANK.VCCIO / VREF / INRD / DIFF_REF) were checked jointly with the pad bits.
  - Only BANK.VCCIO differs between IO_TYPEs; VREF / INRD / DIFF_REF never do. The lift already reads VCCIO.
  - 2.5 V vs 3.3 V is encoded only in the bottom bank tile (PIC_B_DUMMY_VREF F5B14); left/top/right/EBR-end bank tiles encode 2.5 == 3.3 == NONE in the vendor DB, and L/R twin pairs differ in no non-routing tile at all. A 3.3 V bottom bank sets no bits, so its tile is absent from the decoded config: `bank_vccio_exact` takes "3.3" from the pad's own PIC_B tile.
  - Decidable and now lifted: OUTPUT_MLVDS25E at DRIVE 16 in a 3.3 V bank = LVCMOS33D (LVCMOS25D/LVCMOS33D differ only in F5B14).
  - Proven bit-identical (whole CRAM, same design): LVCMOS33 = LVTTL33 = BLVDS25/LVPECL33/MLVDS25 (Diamond fallback) ; LVCMOS33 = PCI33 = LVTTL33 at DRIVE 16; SSTL25_I = LVCMOS25 (2.5 V, NONE, d8) and SSTL25_I = LVCMOS33 on L/R/T; LVCMOS12 = LVCMOS15 at d12/d16, LVCMOS15 = LVCMOS18 at d16; LVCMOS25D = LVDS25E = BLVDS25E at 2.5 V d16; HSTL18_I = SSTL18_I on pads B/D (DB option bits identical; the SSTL18_I extra bits of pads A/C are pad B/D's own base bits).
- #204 CLAMP / DRIVE (coverage7, `machxo2_pio_clamp_specimens.py`, 19 Diamond builds):
  - Output-pad CLAMP: ON / OFF / default are bit-identical for PCI33 and LVCMOS33 outputs (whole CRAM): output CLAMP is not in the bitstream (`PIO.CLAMP NOT_IN_BITSTREAM`, proof). Input CLAMP is `PIOD`-slot F5B41 (decoded: input pads MATCH).
  - OPENDRAIN=ON carries DRIVE in (bank VCCIO bits, pad drive code): LVCMOS33 / LVCMOS18 OD at DRIVE 4 / 8 / 12 / 16 have four distinct bit sets; Diamond folds them into the 1.2 / 1.8 / 2.5 V bank codes. DRIVE 16 = bank 2.5 V + code `LV_H` (14 / 14 specimens), LVCMOS25 DRIVE 24 = no bank bits + code `LV_I` (1 / 1); both lifted (`_resolve_od_drive`, only with OPENDRAIN ON).
  - Bidir OPENDRAIN=ON (#240; `twins/pio/od_bi_{on,off}_LVCMOS33[_d4|_d12|_d16]`, `machxo2_rule_pairs.py`, 2026-12-16): ON sets DRIVE bit idx4 (F4B21), clears idx3 / idx5 (F4B19 / F4B23) and the PCI clamp F4B41; the other DRIVE bits still code the drive.
    - Decode: `db_overrides._add_bidir_od_codes` (OPENDRAIN `ON_BIDIR`, DRIVE `OD<n>`, guarded by OE + RCV bits), mapped to ON / n in `_resolve_bidir_od`. Pair proofs feed `pio-opendrain-off` for bidir and output pads.
    - Not decoded: LVCMOS18 DRIVE 8 ON (bank-1.8 V code, `od_bi_*_LVCMOS18_d8`); PULLMODE=UP (Diamond drops OPENDRAIN, builds bit-identical, `od_bi_*_LVCMOS33_up`).
  - Remaining DRIVE NOT_IN_BITSTREAM: 3 input pads with output enable clear (`bb_ts_high_*`), no drive bits exist.

## Left-edge PCLK pad + secondary taps (coverage4 ifsce_L, #109 #205)

- `G_VSRX0100` mux: `G_JPCLKT31` and `G_JPCLKT40` share bit `F25B0` (CENTER6); decode took the later one. LCMXO2-1200 has no side-4 pad, so `MachXO2Lift.resolve_pclk_ties` picks the tied source whose PCLKT pad has `PIO<x>.BASE_TYPE` set (JPCLKT31 -> pad PCLKT3_1, Diamond `JINCK1 -> JPCLKT31 -> VSRX0100`).
- Left-edge PIC_L0 taps: `VSTX1000` (spine 1) -> `HSBX0200` -> group wire `0101`; `VSTX1100` (spine 5) -> `HSBX0600` -> `0501`, alongside the existing 0600/0700 -> 0100/0500 -> `0201`/`0601`. Keyed in `_VSTX_EDGE` / `_HSB_EDGE_TAP0`.
- Gate coverage4 `batch15-20261215` -> this change: pips ORACLE_ONLY 22 -> 12, net MISMATCH 1 -> 0, FF clk ORACLE_ONLY 4 -> 0, IOLP MISMATCH 4 -> 0, `global_drop` DISAGREE 5 / INCONCLUSIVE 7 -> 0.
- Open: `JC<n> -> JPADDT<x> -> PADDT<x>_PIO` pad-tristate hops at the off-grid pad column (both_L, both_R; 4 pips); lift does not model the pad T path.

## Right-edge secondary taps (coverage11 iof_R_m1..3, #238)

- Diamond route: `HSSX0500` (R6C18 / R11C18) -> `VSTX0700` (R3C22 / R8C22) -> `HSBX0500` of rows in the group -> `HSBX0501` -> `H00L` -> IOLOGIC CLK/CE.
- Right-edge column (graph max_col): `G_VSTX0700` is spine 5 (left edge: spine 6); `G_HSBX0501` resolves to the same-column `HSBX0500` tap (tap column would be off-die). Other right-edge VSTX/HSBX names unproven.
- Gate coverage11 + globals (f238): iof_R_m1..3 pips ORACLE_ONLY 14 -> 0, net MISMATCH 1 -> 0, IOLP/PIO MISMATCH -> 0. Coverage11 pips missing 49 -> 9, nets wrong 7 -> 4 (rest are other issues).
