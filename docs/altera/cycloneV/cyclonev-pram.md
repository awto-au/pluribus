# Cyclone V PRAM (peripheral RAM) decode

Scope: the cleartext PRAM section of a `.rbf`, any Cyclone V die with tables. CRAM is never read, so encrypted images decode.
Tool: `scripts/cyclonev_pram_decode.py {cff,oracle,images,all}` (+ `scripts/cyclonev_pram_core.py`), log `tmp/logs/cyclonev_pram_decode.log`.
Image-specific output stays in `vendor-analysis/altera/pram/` (gitignored); images are named by label in a local config.

## Provenance and trust boundary

The image decoder is exploratory and **Mistral-seeded**, not a cleanly derived
Cyclone V PRAM decoder:

- `cyclonev_pram_core.light_tables()` reads Mistral `cvd-<die>.cc`,
  `data/<die>-pram.txt`, `data/<die>-iob.txt`, `data/models.txt`, package data
  and the `*-mux.txt` block semantics through `cyclonev_native_tables.py`.
- The exact checkout used is Ravenslofty/mistral commit
  `d509238a203aadbb76291ab06543a401df91cf54`; its PRAM table first appears in
  Olivier Galibert's initial public generator commit
  `aa583a7ec8b5db0c5b7df516bf515ecbe94b2295` (2020-12-25). That repository
  provides the tables and loader, but no experiment log or vendor-source
  derivation for the original PRAM addresses or mux semantics.
- `lifters/cyclonev_clean/pram.py` independently derives the total CFF address
  space and per-block extents from Quartus-shipped `asmdb.ddb`. It reproduces
  Mistral's extents, but does **not** yet independently derive strip sizes/order,
  address reversal, block-instance coordinates, or in-block field positions.
- The Quartus oracles below independently check only limited semantics: varying
  e50f fPLL fields and selected e50f GPIO features. Constant fields do not pin a
  position. All die-0x13 semantic fields remain tier T (table only).

Consequently, clear PRAM framing/CRCs and raw byte/bit differences are facts;
most named per-image settings are hypotheses inherited from Mistral. “Every set
bit is claimed” is internal consistency with the imported map, not independent
proof of that map.

## Geometry (container, validated by frame CRC16 on every file)

The frame size/count and CRC chain are observed from the files. Per-strip sizes,
strip order and the serial-bit-to-strip mapping below are Mistral-sourced and
are not yet independently derived from the Quartus writer.

- `S` = sync offset (0x80). Option RAM is 32 strips x 40 bits; PRAM follows. `fs` = die `frame_size` (words).
- PRAM frame = `4*fs + 8` bytes (CRC16 in the last 2). First PRAM frame at file offset `pram_frame_bytes + 104`.
- Frame count = `ceil(mpram / fs)`, `mpram = max(pram_sizes)`. 32 strips (chains); `pram_sizes[s]` bits each.
- Bit `i` of strip `s`: `base = mpram - i - 1`; byte `= pram_off + 4 + (s>>3) + 4*base + 8*(base // fs)`; mask `1 << (s&7)`.
- Die 0x05 (5CEBA4): `fs=129`, 64 frames x 524 B, 14 strips, 51,101 bits. Die 0x13 (5CEBA7): `fs=227`, 58 frames x 916 B, 16 strips, 113,922 bits.
- Field positions = `(strip, start) + mux offsets` from the native tables (`scripts/cyclonev_native_tables.py`, Mistral `data/` bootstrap). `cyclonev_pram_core.owners()` lists the claiming field of every PRAM position.
- Tile identity for GPIO needs a package table; the PRAM alone gives tile coordinates and pad index, not ball names.

## Quartus config-field CSVs (`zb8` / `zb16`)

- Parsed to roles and groups (`stage cff`). Prediction P1 (written first) held:
  - IO-cell and LVDS groups: 152 rows = 4 pads x 38 bits, `BIT_SEQ` 0..37 per pad, 252/252 (zb8) and 320/320 (zb16) pads.
  - PLL: 348 rows per group (zb16 4 groups, zb8 2); same field list in every group (offsets relative to group start).
  - `BINDEX` unique per file. CSV rows: zb8 10,361, zb16 13,729 vs PRAM bits 51,101 (die 0x05) / 113,922 (die 0x13): the CSV names a subset (27% / 12%).
- Files are byte-identical in all 7 die directories: not die-specific. Block counts: zb16 has 4 PLL groups = die 0x05's 4 fPLL; die 0x13 has 7 fPLL, so neither file is a per-die map.
- (BROW, BCOL, BINDEX) -> PRAM position is NOT established as a formula:
  - CSV counter fields run 9 bits per lo/hi half, PRAM tables use 8 + separate bypass / odd-duty bits (one per counter, in other offset ranges).
  - CSV counter order is C4..C0 with stride 18; PRAM DPRIO range is C0..C8 with stride 16, opposite direction. No single affine `BINDEX -> offset` exists even inside the counter range; the bridge is per field.
  - The 9th CSV bit of each counter half (bypass vs odd-duty assignment) has no value check.
- Use today: field-name bridge for PLL M / N / counter lo / hi; everything else (IO cells, LVDS) has no name correspondence with the PRAM tables.

## Oracle check: FPLL against Quartus post-fit `.vo`

Corpus `corpus/cyclonev` (die 0x05, 15 builds with one enabled PLL), `defparam`s of `FRACTIONAL_PLL` and `PLL_OUTPUT_COUNTER` vs the raw PRAM field of the enabled FPLL tile (`stage oracle`).

- Prediction P2: every mapped field equals its defparam. Result: 636 / 651 comparisons equal; the 15 misses are all one field (`cp_comp`, 0 / 15: PRAM bit 0, oracle true). Constant in the corpus, so polarity or bit identity of that field is wrong in the table (issue filed).
- Field tiers (computed): V = 5 fields whose value varies across builds and always matched (M hi / lo, output-counter hi / lo / odd-duty); C = 37 matched but constant.
- Position-pinned bits (both 0 and 1 seen, always equal): 14 of 493 compared bit positions. The corpus varies PLL settings little; the claim is "consistent", not "every bit pinned".
- PLL counter formula `fout = fref * M / (N * C)` with `M = hi + lo`, `C = hi + lo` of the used counter (checked on the 75 MHz build: M=12, N=2, C=4).
- Other Quartus evidence for die 0x05 (not re-run here): GPIO `drive_strength` 51 names MATCH, 0 MISMATCH (`docs/altera/cycloneV/cyclonev-blockmux-fuzz-status.md`); pin used / direction / bus_hold / open_drain 100% over 236 designs (`docs/altera/cycloneV/cyclonev-native-decoder.md`).
- Not covered by any Quartus pair on any die: IO-standard variants beyond the fuzzed set, OCT termination names, DLL, DQS16 internals, clock-mux selects (presence only), HMC, HSSI, HIP, PMA3.

## Tiers for decoded images

- G: selected GPIO field families on die 0x05. This tag is coarser than the
  evidence: the drive-strength fuzz validated 51 requested names, but did not
  test every value appearing in the DJI images (including combined/default
  names); bus-hold/open-drain were checked on the corpus.
- V / C: FPLL fields from the oracle run above, die 0x05.
- T: all other claimed fields, and every field on die 0x13 (same mux tables, tile offsets from the die's `pram.txt`).
- U: set PRAM bit claimed by no mux.
- Mistral-map alignment control (P3; dependent, not independent validation):
  over all 8 unique Lightbridge Cyclone V images (3 die
  0x05, 5 die 0x13), set bits claimed by no field = 0 with the geometry above;
  with every claim shifted by +1 / +2 / +3 positions, 234-376 (die 0x05) and
  657-778 (die 0x13) set bits fall outside all claims. 4,661 (die 0x05) and
  13,174 (die 0x13) PRAM positions belong to no field and are 0 in all 8
  images.

## All Lightbridge Cyclone V revisions (exploratory, 2026-10-31)

The image stage was rerun over the complete unique set using
`tmp/lb_models/cyclonev_pram_images.json`; log:
`tmp/logs/cyclonev_pram_decode.log`.

The last column below is Mistral-seeded decoder output, not a cleanly proven
recovery. Die 0x13 has no semantic Quartus oracle at all.

| Image | Die | Set / claimed PRAM bits | Non-default fields | Mistral-seeded hypothesis |
|---|---:|---:|---:|---|
| m1900 2107 | 0x05 | 4,420 / 4,420 | 423 | two fPLLs: M/N 56/5 and 15/2 |
| m1900 2144 | 0x05 | 4,426 / 4,426 | 425 | same PLL ratios; GPIO/DQS/clock-mux delta from 2107 |
| m1900 2322 | 0x05 | 4,253 / 4,253 | 345 | same two PLL ratios, relocated instances/counters; fewer configured GPIO/DQS fields |
| m2000 2107 | 0x13 | 8,132 / 8,132 | 329 | two fPLLs: M/N 42/5 and 15/2; PMA3 fields present |
| m2000 2321 | 0x13 | 8,138 / 8,138 | 315 | two fPLLs; no non-default PMA3 fields reported |
| m2000 2322 / m2003 2322 | 0x13 | 8,138 / 8,138 | 315 | same summary as 2321 |
| m2002 2107 | 0x13 | 8,142 / 8,142 | 346 | two fPLLs; PMA3 fields present |
| m2002 2109 | 0x13 | 8,139 / 8,139 | 344 | same PLL ratios; small peripheral delta from 2107 |

The raw same-die difference counts are useful despite opaque CRAM. The block and
field attribution in parentheses remains Mistral-seeded:

- m2000 2321 -> 2322: **4 PRAM bits, 2 fields**, both `CMUXVG`.
- m2002 2107 -> 2109: **49 PRAM bits, 21 fields** (GPIO, DQS16 and peripheral
  clock muxes; no PLL-field difference).
- m1900 2107 -> 2144: **322 PRAM bits, 120 fields**.
- m1900 2107 -> LB2 2322: **353 PRAM bits**; the imported map attributes these
  to 173 fields, including fPLL instance/counter placement.

These are peripheral/configuration differences only. Equality or a small delta
in PRAM does not imply equality of the opaque CRAM design, and the semantic
attributions must not be promoted above their evidence tiers.

## Gaps

- No hardware or Quartus semantic pair for die 0x13; its named PRAM results are
  Mistral-table hypotheses. Frame boundaries and CRCs are independent; the
  claim fit is not.
- Default values of GPIO fields depend on the package (bonded pin or not); decode assumes the model's package.
- CRAM-resident parts of the peripheral configuration (PMA3 `c` muxes, inverters, core routing) need CRAM; not read for encrypted images.
- Proposed Quartus set to close the IO gaps (<= 30 builds, one change per pair, same placement, predictions first): drive strength x I/O standard on one pin (~12), OCT series / parallel termination (~6), slew rate and weak pull-up (4), LVDS pair vs single-ended (2), DQS group usage (2), DLL on / off (2). Expected: only the field of the changed setting differs in the PRAM; no run yet.
