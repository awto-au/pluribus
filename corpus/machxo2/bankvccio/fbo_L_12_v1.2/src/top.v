module top (input clk, output q0, output d0, output d1, output d2, output d3, output d4, output d5, output d6, output d7, output d8, output d9, output d10, output d11);
  reg t0; always @(posedge clk) t0 <= ~t0; assign d0 = t0;
  reg t1; always @(posedge clk) t1 <= ~t1; assign d1 = t1;
  reg t2; always @(posedge clk) t2 <= ~t2; assign d2 = t2;
  reg t3; always @(posedge clk) t3 <= ~t3; assign d3 = t3;
  reg t4; always @(posedge clk) t4 <= ~t4; assign d4 = t4;
  reg t5; always @(posedge clk) t5 <= ~t5; assign d5 = t5;
  reg t6; always @(posedge clk) t6 <= ~t6; assign d6 = t6;
  reg t7; always @(posedge clk) t7 <= ~t7; assign d7 = t7;
  reg t8; always @(posedge clk) t8 <= ~t8; assign d8 = t8;
  reg t9; always @(posedge clk) t9 <= ~t9; assign d9 = t9;
  reg t10; always @(posedge clk) t10 <= ~t10; assign d10 = t10;
  reg t11; always @(posedge clk) t11 <= ~t11; assign d11 = t11;
  assign q0 = clk;
endmodule
