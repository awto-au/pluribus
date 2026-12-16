module top (input clk, inout io0, output q0);
reg t, oe, r;
always @(posedge clk) begin t <= ~t; oe <= ~oe; r <= io0; end
assign io0 = oe ? t : 1'bz;
assign q0 = r;
endmodule
