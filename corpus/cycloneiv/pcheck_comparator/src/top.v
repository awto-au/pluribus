module top(input clk, input [7:0] a, input [7:0] b, output ge);
  reg r;
  always @(posedge clk) r <= (a >= b);
  assign ge = r;
endmodule
