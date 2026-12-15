module top (input clk, output d0, output d1, output d2, output d3);
  reg t0; always @(posedge clk) t0 <= ~t0; assign d0 = t0;
  reg t1; always @(posedge clk) t1 <= ~t1; assign d1 = t1;
  reg t2; always @(posedge clk) t2 <= ~t2; assign d2 = t2;
  reg t3; always @(posedge clk) t3 <= ~t3; assign d3 = t3;
endmodule
