`define PLURIBUS_VENDOR_SYNTH
module fuzz (
    input wire clk,
    output wire out0
);

wire vcc = 1'b1;
wire clko_w;
assign clko_w = clk;
reg out0_r;
always @(posedge clko_w) out0_r <= ~out0_r;
assign out0 = out0_r;

endmodule
