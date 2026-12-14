module top(input clk, input [7:0] a, input [7:0] b, output [8:0] sum);
  reg [8:0] r;
  always @(posedge clk) r <= a + b;
  assign sum = r;
endmodule
