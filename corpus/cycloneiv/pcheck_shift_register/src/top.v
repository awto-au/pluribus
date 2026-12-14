module top(input clk, input din, output dout);
  reg [15:0] sr;
  always @(posedge clk) sr <= {sr[14:0], din};
  assign dout = sr[15];
endmodule
