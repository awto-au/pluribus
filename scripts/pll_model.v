// Behavioural MachXO2 EHXPLLJ (INT_DIVD feedback), SIMULATION ONLY.
// Dividers come from the bitstream (pll_decode.py); Fvco = Fin * FB_DIV / I_DIV,
// Fout = Fvco / OUT_DIV.  Input period is measured from CLKI, so the model follows
// whatever reference the testbench drives.  Not modelled: phase (CPHASE words),
// lock time (LOCK rises at the first measured period), jitter, VCO range, WB port.
`timescale 1ns/1ps
module pll_model #(
    parameter integer I_DIV = 1, FB_DIV = 1,
    parameter integer OP_DIV = 1, OS_DIV = 1, OS2_DIV = 1, OS3_DIV = 1
) (
    input  wire CLKI,
    output reg  CLKOP = 1'b0, CLKOS = 1'b0, CLKOS2 = 1'b0, CLKOS3 = 1'b0,
    output reg  LOCK = 1'b0
);
    realtime t_prev = 0.0, t_in = 0.0;
    always @(posedge CLKI) begin
        if (t_prev != 0.0) begin t_in = $realtime - t_prev; LOCK <= 1'b1; end
        t_prev = $realtime;
    end
    // half period of an output = Tin * I_DIV / FB_DIV * OUT_DIV / 2
    function realtime half(input integer d);
        half = t_in * I_DIV * d / FB_DIV / 2.0;
    endfunction
    always @(posedge LOCK) begin : gen_op   forever begin #(half(OP_DIV))  CLKOP  = ~CLKOP;  end end
    always @(posedge LOCK) begin : gen_os   forever begin #(half(OS_DIV))  CLKOS  = ~CLKOS;  end end
    always @(posedge LOCK) begin : gen_os2  forever begin #(half(OS2_DIV)) CLKOS2 = ~CLKOS2; end end
    always @(posedge LOCK) begin : gen_os3  forever begin #(half(OS3_DIV)) CLKOS3 = ~CLKOS3; end end
endmodule

// EHXPLLJ with the PLL0 WISHBONE register file, SIMULATION ONLY; replaces the Diamond library
// model, whose divider compare (==) stalls an output when a WB write lowers the terminal count (#246).
// Regs (byte layout as Diamond's model): 0x06..0x09 = CLKOP/OS/OS2/OS3 div-1 (bits 6:0), 0x14 CLKI div-1,
// 0x15 CLKFB div-1. Outputs: 0-degree aligned (CPHASE = div-1), divider reloads at >= (new value next count).
// Not modelled: phase/FPHASE, fracN, lock time, reset bits (reg 7 bit 7 PLLRST_ENA is stored only).
module EHXPLLJ #(
    parameter FIN = "100.0000",
    parameter integer CLKI_DIV = 1, CLKFB_DIV = 1, CLKOP_DIV = 1, CLKOS_DIV = 1, CLKOS2_DIV = 1, CLKOS3_DIV = 1,
    parameter CLKOP_ENABLE = "ENABLED", CLKOS_ENABLE = "ENABLED", CLKOS2_ENABLE = "ENABLED", CLKOS3_ENABLE = "ENABLED",
    parameter integer CLKOP_CPHASE = 0, CLKOS_CPHASE = 0, CLKOS2_CPHASE = 0, CLKOS3_CPHASE = 0,
    parameter integer CLKOP_FPHASE = 0, CLKOS_FPHASE = 0, CLKOS2_FPHASE = 0, CLKOS3_FPHASE = 0,
    parameter FEEDBK_PATH = "CLKOP", FRACN_ENABLE = "DISABLED", parameter integer FRACN_DIV = 0,
    parameter PLL_USE_WB = "DISABLED",
    parameter CLKOP_TRIM_POL = "RISING", parameter integer CLKOP_TRIM_DELAY = 0,
    parameter CLKOS_TRIM_POL = "RISING", parameter integer CLKOS_TRIM_DELAY = 0,
    parameter VCO_BYPASS_A0 = "DISABLED", VCO_BYPASS_B0 = "DISABLED", VCO_BYPASS_C0 = "DISABLED", VCO_BYPASS_D0 = "DISABLED",
    parameter integer PREDIVIDER_MUXA1 = 0, PREDIVIDER_MUXB1 = 0, PREDIVIDER_MUXC1 = 0, PREDIVIDER_MUXD1 = 0,
    parameter OUTDIVIDER_MUXA2 = "DIVA", OUTDIVIDER_MUXB2 = "DIVB", OUTDIVIDER_MUXC2 = "DIVC", OUTDIVIDER_MUXD2 = "DIVD",
    parameter integer PLL_LOCK_DELAY = 200, PLL_LOCK_MODE = 0,
    parameter REFIN_RESET = "DISABLED", SYNC_ENABLE = "ENABLED", INT_LOCK_STICKY = "ENABLED",
    parameter DPHASE_SOURCE = "DISABLED", STDBY_ENABLE = "DISABLED", PLLRST_ENA = "DISABLED",
    parameter MRST_ENA = "DISABLED", DCRST_ENA = "DISABLED", DDRST_ENA = "DISABLED", INTFB_WAKE = "DISABLED"
) (
    input CLKI, CLKFB, PHASESEL1, PHASESEL0, PHASEDIR, PHASESTEP,
    input LOADREG, STDBY, PLLWAKESYNC, RST, RESETM, RESETC, RESETD,
    input ENCLKOP, ENCLKOS, ENCLKOS2, ENCLKOS3, PLLCLK, PLLRST, PLLSTB, PLLWE,
    input PLLADDR4, PLLADDR3, PLLADDR2, PLLADDR1, PLLADDR0,
    input PLLDATI7, PLLDATI6, PLLDATI5, PLLDATI4, PLLDATI3, PLLDATI2, PLLDATI1, PLLDATI0,
    output reg CLKOP = 1'b0, CLKOS = 1'b0, CLKOS2 = 1'b0, CLKOS3 = 1'b0,
    output reg LOCK = 1'b0,
    output REFCLK, INTLOCK, DPHSRC, CLKINTFB,
    output PLLDATO7, PLLDATO6, PLLDATO5, PLLDATO4, PLLDATO3, PLLDATO2, PLLDATO1, PLLDATO0,
    output PLLACK
);
    reg [7:0] r [0:31];
    integer i;
    initial begin
        for (i = 0; i < 32; i = i + 1) r[i] = 8'h00;
        r[6] = CLKOP_DIV - 1; r[7] = CLKOS_DIV - 1; r[8] = CLKOS2_DIV - 1; r[9] = CLKOS3_DIV - 1;
        r[8'h14] = CLKI_DIV - 1; r[8'h15] = CLKFB_DIV - 1;
    end
    function integer dv(input integer a); dv = r[a][6:0] + 1; endfunction

    // WB slave: ACK one PLLCLK after STB (as Diamond's model), synchronous write on the ACK edge
    wire [4:0] wa = {PLLADDR4, PLLADDR3, PLLADDR2, PLLADDR1, PLLADDR0};
    wire [7:0] wd = {PLLDATI7, PLLDATI6, PLLDATI5, PLLDATI4, PLLDATI3, PLLDATI2, PLLDATI1, PLLDATI0};
    reg ack = 1'b0;
    always @(posedge PLLCLK) begin
        ack <= PLLSTB === 1'b1 && PLLRST !== 1'b1 && !ack;
        if (PLLSTB === 1'b1 && PLLWE === 1'b1 && PLLRST !== 1'b1 && !ack) r[wa] <= wd;
    end
    assign PLLACK = ack & (PLLSTB === 1'b1);
    assign {PLLDATO7, PLLDATO6, PLLDATO5, PLLDATO4, PLLDATO3, PLLDATO2, PLLDATO1, PLLDATO0} =
           (PLLSTB === 1'b1) ? r[wa] : 8'h00;

    // VCO = Fin * CLKFB / CLKI * (feedback output divider); Fin measured from CLKI
    function integer fb_div;
        fb_div = (FEEDBK_PATH == "INT_DIVD" || FEEDBK_PATH == "CLKOS3") ? dv(9) :
                 (FEEDBK_PATH == "INT_DIVC" || FEEDBK_PATH == "CLKOS2") ? dv(8) :
                 (FEEDBK_PATH == "INT_DIVB" || FEEDBK_PATH == "CLKOS")  ? dv(7) : dv(6);
    endfunction
    realtime t_prev = 0.0, t_in = 0.0;
    always @(posedge CLKI) begin
        if (t_prev != 0.0) begin t_in = $realtime - t_prev; LOCK <= 1'b1; end
        t_prev = $realtime;
    end
    integer c0 = 0, c1 = 0, c2 = 0, c3 = 0;
    always @(posedge LOCK) begin : vco
        forever begin
            #(t_in * dv(8'h14) / (dv(8'h15) * fb_div()) / 2.0);
            c0 = c0 + 1; if (c0 >= dv(6)) begin c0 = 0; CLKOP  = ~CLKOP;  end
            c1 = c1 + 1; if (c1 >= dv(7)) begin c1 = 0; CLKOS  = ~CLKOS;  end
            c2 = c2 + 1; if (c2 >= dv(8)) begin c2 = 0; CLKOS2 = ~CLKOS2; end
            c3 = c3 + 1; if (c3 >= dv(9)) begin c3 = 0; CLKOS3 = ~CLKOS3; end
        end
    end
    assign CLKINTFB = (FEEDBK_PATH == "INT_DIVD" || FEEDBK_PATH == "CLKOS3") ? CLKOS3 :
                      (FEEDBK_PATH == "INT_DIVC" || FEEDBK_PATH == "CLKOS2") ? CLKOS2 :
                      (FEEDBK_PATH == "INT_DIVB" || FEEDBK_PATH == "CLKOS")  ? CLKOS : CLKOP;
    assign REFCLK = CLKI, INTLOCK = LOCK, DPHSRC = 1'b0;
endmodule
