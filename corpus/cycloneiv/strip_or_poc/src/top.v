module top(input clk, input a, input b, input c, input d, output q);
  reg r;
  always @(posedge clk) r <= (a & b & c) | d;
  assign q = r;
endmodule
