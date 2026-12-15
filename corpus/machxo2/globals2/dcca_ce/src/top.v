module top (
    input wire clk,
    input wire en,
    output wire q
);
wire clko;
DCCA u0 (.CLKI(clk), .CE(en), .CLKO(clko));
reg qr; always @(posedge clko) qr <= ~qr;
assign q = qr;
endmodule
