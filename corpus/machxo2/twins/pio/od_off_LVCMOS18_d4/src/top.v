module top (input clk, output d0);
  reg t0; always @(posedge clk) t0 <= ~t0; assign d0 = t0;
endmodule
