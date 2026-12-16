module top (input clk, input i0, input i1, output d0, output d1, output q0, output q1);
  reg t0; always @(posedge clk) t0 <= ~t0; assign d0 = t0;
  reg t1; always @(posedge clk) t1 <= ~t1; assign d1 = t1;
  reg r0; always @(posedge clk) r0 <= i0; assign q0 = r0;
  reg r1; always @(posedge clk) r1 <= i1; assign q1 = r1;
endmodule
