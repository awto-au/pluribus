module top (clk, din, dout);
  input clk, din;
  output dout;
  wire dz;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY31")) u_d (.A(din), .Z(dz));
  reg q; always @(posedge clk) q <= dz;
  assign dout = q;
endmodule
