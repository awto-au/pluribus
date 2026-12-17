"""design_doc.py smoke test (#249) on a synthetic lift: sections, evidence tags, unverified claims, formal downgrade."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "design_doc.py"


def build(tmp):
    db = tmp / "p.db"
    env = dict(os.environ, PLURIBUS_DB_BACKEND="sqlite", PLURIBUS_SQLITE_PATH=str(db))
    subprocess.run([sys.executable, "-c", "import schema; schema.init()"], cwd=ROOT, env=env, check=True, timeout=60)
    c = sqlite3.connect(db)
    c.execute("insert into bitstreams(id,label,filename,device,package,family) values (1,'T1','t.bin','LCMXO2-1200','TQFP100','machxo2')")
    pins = {"CLKOS": {"net": "n1"}, "CLKOP": {"net": "n2"}, "CLKOS2": {"net": "n3"}, "CLKOS3": {"net": "n4"}}
    par = {"CLKI_DIV": 1, "CLKFB_DIV": 10, "CLKOP_DIV": 2, "CLKOS_DIV": 4, "CLKOS2_DIV": 8, "CLKOS3_DIV": 2,
           "FEEDBK_PATH": "INT_DIVD", "PLL_USE_WB": "ENABLED"}
    c.execute("insert into hard_ip(bitstream,name,prim,params,pins,not_lifted) values (1,'R0C0','EHXPLLJ',?,?,'[]')", (json.dumps(par), json.dumps(pins)))
    for net, n in (("n1", 10), ("n2", 5), ("n3", 7)):
        c.execute("insert into clock_domain_summary(bitstream,clk_net,ff_count) values (1,?,?)", (net, n))
    c.execute("insert into cdc_synchronisers(bitstream,src_ff,src_clk,stage1_ff,stage2_ff,dst_clk) values (1,'a','n1','b','c','n3')")
    bf = [{"bit": 0, "name": "X", "status": "explained", "expect": [{"kind": "ff_level", "ffs": {"0": "f"}}]},
          {"bit": 1, "name": "Y", "status": "partially"}]
    c.execute("insert into spi_registers(bitstream,bank,address,name,bit_fields,direction,width,frame,status) "
              "values (1,'WRITE',2,'REGX',?, 'W','1','CS_L a8 02 v CS_H','partially')", (json.dumps(bf),))
    c.commit()
    c.close()
    return db


def test_design_doc_smoke(tmp_path):
    db = build(tmp_path)
    board = tmp_path / "board"
    board.mkdir()
    (board / "board.toml").write_text('[board]\nname="B"\n[pll]\nfin_mhz=25.0\n[bitstreams.T1]\nbin="x"\n')
    (board / "design_doc.toml").write_text(
        '[annotation_class]\n"spi:REG02.bit1"="sim"\n'
        '[[claim]]\nsection="trigger"\ntext="needs missing anchor"\nevidence="sim"\nsource="s"\nneeds=["spi:REG09.bit0"]\n'
        '[[claim]]\nsection="trigger"\ntext="plain"\nevidence="structural"\nsource="s"\n')
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "T1_rtl_report.json").write_text(json.dumps({
        "fsms": [], "chains": [], "equiv": {"proven": 3, "total": 3},
        "order_evidence": {"classes": {"formal-arith": {"vectors": 1, "bits": 8}},
                           "vectors": [{"name": "v", "kind": "cnt", "bits": 8, "order": "formal-arith"}],
                           "negative_controls": {}}}))
    (stage / "annotations.resolution.json").write_text(json.dumps(
        {"summary": {"resolved": 0, "ambiguous": 0, "orphan": 1, "version_local_anchors": 0},
         "annotations": [{"anchor": "spi:REG09.bit0", "name": "N", "status": "orphan", "desc": "d", "evidence": "e"}]}))
    out = tmp_path / "T1_design.md"
    env = dict(os.environ, PLURIBUS_REPO=str(ROOT))
    r = subprocess.run([sys.executable, str(SCRIPT), "--label", "T1", "--board", str(board), "--db", str(db),
                        "--stage-dir", str(stage), "--out", str(out)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    t = out.read_text()
    for sec in ("## Summary", "## Block diagram", "## Clock domains, PLL, CDC", "## SPI protocol and register map", "## Capture pipeline",
                "## Trigger path", "## FSMs", "## Arithmetic blocks", "## AWG / DDS", "## 595 front-end", "## Read-back paths",
                "## Naming coverage", "## Pins audit", "## Open questions and gaps"):
        assert sec in t, sec
    assert "```mermaid" in t and "CLKOS 125 MHz" in t                       # clock math from dividers, Fin from board.toml
    assert "not verified on this label: spi:REG09.bit0 unresolved" in t     # orphan anchor flags the claim
    assert "not generated" in t                                             # no pins_audit.tsv
    assert "| 0x02 | REGX | 0 | X | explained | structural |" in t           # expect without sim result = structural
    assert "| 0x02 | REGX | 1 | Y | partially | TSV-only |" in t
    assert "| v | cnt | 8 | formal-arith | none | structural |" in t         # no failing negative control -> not formal
