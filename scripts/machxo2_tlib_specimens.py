"""Construct set for the MachXO2 template library (#203): logic combos, arithmetic, muxes, priority encoders, FSMs.
Same constructs as the Cyclone IV library, copied (families stay separate)."""

# Verilog reduction-operator form per sub-gate: unambiguous, no string surgery.  The two 1-bit sub-gate
# results are combined by a 2-input boolean function applied bit-wise -- expressed as a ternary over the
# 4-row truth table (also unambiguous: no risk of misreading a reduction operator as a binary infix one).
REDUCE_OPS = {"AND": "&", "OR": "|", "XOR": "^", "NAND": "~&", "NOR": "~|", "XNOR": "~^"}
COMBINE_FN = {"AND": lambda x, y: x & y, "OR": lambda x, y: x | y, "XOR": lambda x, y: x ^ y,
              "NAND": lambda x, y: 1 - (x & y), "NOR": lambda x, y: 1 - (x | y), "XNOR": lambda x, y: 1 - (x ^ y)}


def _combine_expr(combine_op, bit_a, bit_b):
    """2-bit-input boolean function as a Verilog expression over 1-bit wires bit_a/bit_b, built from its
    own truth table so the operator choice can't be misparsed as the wrong arity."""
    fn = COMBINE_FN[combine_op]
    rows = [fn(a, b) for a in (0, 1) for b in (0, 1)]  # index = (bit_a<<1)|bit_b
    if rows == [0, 0, 0, 1]:
        return f"({bit_a} & {bit_b})"
    if rows == [0, 1, 1, 1]:
        return f"({bit_a} | {bit_b})"
    if rows == [0, 1, 1, 0]:
        return f"({bit_a} ^ {bit_b})"
    if rows == [1, 1, 1, 0]:
        return f"(~({bit_a} & {bit_b}))"
    if rows == [1, 0, 0, 0]:
        return f"(~({bit_a} | {bit_b}))"
    if rows == [1, 0, 0, 1]:
        return f"(~({bit_a} ^ {bit_b}))"
    raise AssertionError(f"unreachable combine_op {combine_op}")


def gen_logic_combo_specimens():
    """gate(w1 inputs) combined-with gate(remaining inputs), w = 2..6 total.  Widths split roughly in
    half between the two sub-gates; combining gate drawn from the same 6-op set.  Each sub-gate is a
    Verilog reduction op over its own named-input bus; the two 1-bit sub-results are combined via
    _combine_expr (truth-table-derived, not a guessed operator string)."""
    specs = []
    for w in range(2, 7):
        w1 = max(1, w // 2)
        w2 = w - w1
        for inner_op in ("AND", "OR", "XOR"):
            for combine_op in REDUCE_OPS:
                label = f"logic_w{w}_{inner_op.lower()}{w1}_{combine_op.lower()}{w2}"
                ports = ", ".join(f"input i{i}" for i in range(w))
                busA = "{" + ", ".join(f"i{i}" for i in range(w1)) + "}" if w1 > 1 else "i0"
                if w2 == 0:
                    expr = f"({REDUCE_OPS[inner_op]}{busA})"
                else:
                    busB = "{" + ", ".join(f"i{i}" for i in range(w1, w)) + "}" if w2 > 1 else f"i{w1}"
                    expr = _combine_expr(combine_op, f"({REDUCE_OPS[inner_op]}{busA})", f"({REDUCE_OPS[inner_op]}{busB})")
                rtl = (f"module top(input clk, {ports}, output q);\n  reg r;\n"
                       f"  always @(posedge clk) r <= {expr};\n  assign q = r;\nendmodule\n")
                specs.append(dict(name=label, rtl=rtl, n_inputs=w, kind="logic"))
    return specs


def gen_arith_specimens():
    specs = []
    for w in (4, 8):
        a = ", ".join(f"input [{w - 1}:0] a" for _ in range(1))
        rtl_add = (f"module top(input clk, input [{w - 1}:0] a, input [{w - 1}:0] b, output [{w}:0] q);\n"
                   f"  reg [{w}:0] r;\n  always @(posedge clk) r <= a + b;\n  assign q = r;\nendmodule\n")
        rtl_sub = (f"module top(input clk, input [{w - 1}:0] a, input [{w - 1}:0] b, output [{w}:0] q);\n"
                   f"  reg [{w}:0] r;\n  always @(posedge clk) r <= a - b;\n  assign q = r;\nendmodule\n")
        rtl_ge = (f"module top(input clk, input [{w - 1}:0] a, input [{w - 1}:0] b, output q);\n"
                  f"  reg r;\n  always @(posedge clk) r <= (a >= b);\n  assign q = r;\nendmodule\n")
        rtl_gt = (f"module top(input clk, input [{w - 1}:0] a, input [{w - 1}:0] b, output q);\n"
                  f"  reg r;\n  always @(posedge clk) r <= (a > b);\n  assign q = r;\nendmodule\n")
        rtl_eq = (f"module top(input clk, input [{w - 1}:0] a, input [{w - 1}:0] b, output q);\n"
                  f"  reg r;\n  always @(posedge clk) r <= (a == b);\n  assign q = r;\nendmodule\n")
        specs += [
            dict(name=f"add_w{w}", rtl=rtl_add, n_inputs=2 * w, kind="arith"),
            dict(name=f"sub_w{w}", rtl=rtl_sub, n_inputs=2 * w, kind="arith"),
            dict(name=f"cmp_ge_w{w}", rtl=rtl_ge, n_inputs=2 * w, kind="arith"),
            dict(name=f"cmp_gt_w{w}", rtl=rtl_gt, n_inputs=2 * w, kind="arith"),
            dict(name=f"cmp_eq_w{w}", rtl=rtl_eq, n_inputs=2 * w, kind="arith"),
        ]
    return specs


def gen_mux_specimens():
    specs = []
    # 2:1 mux, data widths 1 and 4
    for w in (1, 4):
        if w == 1:
            rtl = ("module top(input clk, input sel, input a, input b, output q);\n  reg r;\n"
                   "  always @(posedge clk) r <= sel ? a : b;\n  assign q = r;\nendmodule\n")
            n_in = 3
        else:
            rtl = (f"module top(input clk, input sel, input [{w - 1}:0] a, input [{w - 1}:0] b, output [{w - 1}:0] q);\n"
                   f"  reg [{w - 1}:0] r;\n  always @(posedge clk) r <= sel ? a : b;\n  assign q = r;\nendmodule\n")
            n_in = 2 * w + 1
        specs.append(dict(name=f"mux2_w{w}", rtl=rtl, n_inputs=n_in, kind="mux"))
    # 4:1 mux, 1-bit data
    rtl4 = ("module top(input clk, input [1:0] sel, input a, input b, input c, input d, output q);\n  reg r;\n"
            "  always @(posedge clk) case (sel) 2'd0: r <= a; 2'd1: r <= b; 2'd2: r <= c; default: r <= d; endcase\n"
            "  assign q = r;\nendmodule\n")
    specs.append(dict(name="mux4_w1", rtl=rtl4, n_inputs=6, kind="mux"))
    return specs


def gen_priority_encoder_specimens():
    specs = []
    for w in (4, 6):
        ports = ", ".join(f"input i{i}" for i in range(w))
        bits = max(1, (w - 1).bit_length())
        cases = "\n".join(f"    else if (i{i}) r <= {bits}'d{i};" for i in range(w))
        rtl = (f"module top(input clk, {ports}, output [{bits - 1}:0] q);\n  reg [{bits - 1}:0] r;\n"
               f"  always @(posedge clk)\n    if (i0) r <= {bits}'d0;\n{cases}\n    else r <= {bits}'d{w};\n"
               f"  assign q = r;\nendmodule\n")
        specs.append(dict(name=f"prio_enc_w{w}", rtl=rtl, n_inputs=w, kind="prio_enc"))
    return specs


def gen_fsm_specimens():
    # Two small Moore FSMs: a 3-state traffic-light-style sequencer, and a 2-state toggle-on-condition.
    rtl_seq3 = ("module top(input clk, input rst, input go, output [1:0] q);\n  reg [1:0] st;\n"
                "  always @(posedge clk)\n    if (rst) st <= 2'd0;\n    else case (st)\n"
                "      2'd0: st <= go ? 2'd1 : 2'd0;\n      2'd1: st <= 2'd2;\n      2'd2: st <= 2'd0;\n"
                "      default: st <= 2'd0;\n    endcase\n  assign q = st;\nendmodule\n")
    rtl_toggle = ("module top(input clk, input rst, input cond, output q);\n  reg st;\n"
                  "  always @(posedge clk)\n    if (rst) st <= 1'b0;\n    else if (cond) st <= ~st;\n"
                  "  assign q = st;\nendmodule\n")
    return [dict(name="fsm_seq3", rtl=rtl_seq3, n_inputs=3, kind="fsm"),
            dict(name="fsm_toggle", rtl=rtl_toggle, n_inputs=2, kind="fsm")]


def all_specimens():
    specs = gen_logic_combo_specimens() + gen_arith_specimens() + gen_mux_specimens() + gen_priority_encoder_specimens() + gen_fsm_specimens()
    seen, out = set(), []
    for s in specs:
        if s["name"] in seen:
            continue
        seen.add(s["name"])
        out.append(s)
    return out
