module top (
    input wire clk,
    output wire q
);
wire gnd = 1'b0, vcc = 1'b1;
wire ref, op, lk;
PLLREFCS u_ref (.CLK0(clk), .CLK1(clk), .SEL(gnd), .PLLCSOUT(ref));
EHXPLLJ #(.CLKOP_DIV(1), .CLKFB_DIV(1), .CLKI_DIV(1), .FEEDBK_PATH("CLKOP"), .CLKOP_ENABLE("ENABLED")) u_pll (
    .CLKI(ref), .CLKFB(op), .RST(gnd), .STDBY(gnd), .RESETM(gnd), .RESETC(gnd), .RESETD(gnd),
    .PHASESEL1(gnd), .PHASESEL0(gnd), .PHASEDIR(gnd), .PHASESTEP(gnd), .LOADREG(gnd),
    .PLLWAKESYNC(gnd), .ENCLKOP(vcc), .ENCLKOS(gnd), .ENCLKOS2(gnd), .ENCLKOS3(gnd),
    .CLKOP(op), .LOCK(lk));
reg qr; always @(posedge clk) qr <= lk;
assign q = qr;
endmodule
