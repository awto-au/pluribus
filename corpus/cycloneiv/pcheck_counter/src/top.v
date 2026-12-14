module top(input clk, input rst, output [7:0] cnt);
  reg [7:0] r;
  always @(posedge clk) if (rst) r <= 8'd0; else r <= r + 8'd1;
  assign cnt = r;
endmodule
