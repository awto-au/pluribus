"""The ONE table of test families. dev.py, tests/conftest.py, test_guard_lint and test_families_table derive from it.

- Every .py under tests/ (bar conftest/__init__) belongs to exactly one family; tests/test_families_table.py enforces it.
- Globs are repo-relative; a trailing "/" means a whole directory.
- Placement is by what the test imports/exercises, not by name; shared-trellis code goes to "mach".
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

FAMILIES: dict[str, dict] = {
    "mach": {
        "title": "MachXO2 (Lattice)",
        "tests": [
            "tests/machxo2_template/",
            "tests/test_machxo2_*.py",
            "tests/test_efb_*.py",
            "tests/test_pll_*.py",
            "tests/test_aw2_sim_tools.py",
            "tests/test_spi_reg_check.py",
            "tests/test_name_cones.py",
            "tests/test_name_derive.py",
            "tests/test_rtl_eval.py",
            "tests/test_analyst_anchors.py",
            "tests/test_wire_gaps.py",
            "tests/test_lut_convention.py",
            "tests/test_vendor_keep_const.py",
            "tests/test_board_release.py",
            "tests/test_pins_audit.py",
            "tests/test_design_doc.py",
            "tests/test_replacement_diff.py",
            "tests/test_native_trellis_threads.py",
        ],
        "script_prefixes": ("machxo2_",),
    },
    "ecp5": {
        "title": "ECP5 (Lattice)",
        "tests": ["tests/test_ecp5_*.py", "tests/test_fabric_coverage.py"],
        "script_prefixes": ("ecp5_",),
    },
    "gowin": {
        "title": "Gowin",
        "tests": ["tests/test_gowin_*.py"],
        "script_prefixes": ("gowin_",),
    },
    "anlogic": {
        "title": "Anlogic",
        "tests": ["tests/test_anlogic_*.py"],
        "script_prefixes": ("anlogic_",),
    },
    "altera": {
        "title": "Altera (Cyclone IV/V)",
        "tests": [
            "tests/cycloneiv_clean/",
            "tests/cyclonev_clean/",
            "tests/test_cycloneiv_*.py",
            "tests/test_cyclonev_*.py",
            "tests/ref_cycloneiv_decompress.py",
            "tests/test_bit_hunter.py",
            "tests/test_microcode_disasm.py",
            "tests/test_banned_inputs.py",
            "tests/test_rules_ledger.py",
            "tests/test_reversing_facts.py",
        ],
        "script_prefixes": ("cycloneiv_", "cyclonev_"),
    },
    # generic engine: schema/db/provenance/reach/verilog writer/guards/tooling; family names only appear as fixture data
    "engine": {
        "title": "generic engine",
        "tests": [
            "tests/test_ad9363_regdecode.py", "tests/test_annexb_slice_stats.py", "tests/test_annotate.py", "tests/test_annotate_board_files.py",
            "tests/test_api.py", "tests/test_bookkeeping.py", "tests/test_claims_regen_stable.py",
            "tests/test_dev.py", "tests/test_errata.py", "tests/test_fastops.py", "tests/test_geo_board.py",
            "tests/test_geo_pattern.py", "tests/test_guard_lint.py", "tests/test_heavy_guard.py",
            "tests/test_heavy_guard_lease.py", "tests/test_import_legacy_lift.py", "tests/test_job_tmp.py",
            "tests/test_native_bitstream_device.py",
            "tests/test_pattern_matchers.py", "tests/test_pins_register.py", "tests/test_progress_headline.py",
            "tests/test_provenance.py", "tests/test_reach3_shift.py", "tests/test_schema_migrated.py",
            "tests/test_sqlite.py", "tests/test_threads_only.py", "tests/test_tiering.py",
            "tests/test_families_table.py", "tests/template_match/",
        ],
        "script_prefixes": (),   # catch-all for scripts/
    },
}

NOT_TESTS = {"conftest.py", "__init__.py"}


def _expand(glob: str) -> list[Path]:
    return sorted(REPO.glob(glob.rstrip("/")))


def paths(family: str) -> list[str]:
    """Repo-relative pytest args for one family."""
    return [str(p.relative_to(REPO)) for g in FAMILIES[family]["tests"] for p in _expand(g)]


def all_paths() -> list[str]:
    return [p for f in FAMILIES for p in paths(f)]


def files(family: str) -> set[str]:
    """Every .py file the family owns (dirs expanded)."""
    out: set[str] = set()
    for p in paths(family):
        full = REPO / p
        out |= {str(q.relative_to(REPO)) for q in ([full] if full.is_file() else full.rglob("*.py"))}
    return out


def family_of_test(relpath: str) -> list[str]:
    return [f for f in FAMILIES if relpath in files(f)]


def family_of_script(name: str) -> str:
    for f, spec in FAMILIES.items():
        if name.startswith(spec["script_prefixes"]):
            return f
    return "engine"
