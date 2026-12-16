module top (input clk, input i0, output q0);
  reg r0; always @(posedge clk) r0 <= i0; assign q0 = r0;
endmodule
