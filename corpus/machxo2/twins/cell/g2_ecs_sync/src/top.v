module top (
    input wire clk,
    output wire q
);
wire gnd = 1'b0;
wire ecs, eclk;
ECLKBRIDGECS u0 (.CLK0(clk), .CLK1(clk), .SEL(gnd), .ECSOUT(ecs));
assign eclk = ecs;
reg qr; always @(posedge eclk) qr <= ~qr;
assign q = qr;
endmodule
