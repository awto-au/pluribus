module top (input clk, output d0, output d1);
  reg t0; always @(posedge clk) t0 <= ~t0; assign d0 = t0;
  reg t1; always @(posedge clk) t1 <= ~t1; assign d1 = t1;
endmodule
