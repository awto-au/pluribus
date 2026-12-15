module top (
    input wire clk,
    input wire rst,
    input wire ce,
    input wire d,
    output wire q
);
reg [99:0] r0;
always @(posedge clk) if (rst) r0 <= 0; else if (ce) r0 <= {r0[98:0], d};
reg qr; always @(posedge clk) qr <= ^{r0[99]};
assign q = qr;
endmodule
