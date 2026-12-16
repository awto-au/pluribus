module top (clk, d0, d1, q0, q1);
  input clk, d0, d1;
  output q0, q1;
  wire z0;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY16")) u0 (.A(d0), .Z(z0));
  FD1S3AX #(.GSR("DISABLED")) f0 (.D(z0), .CK(clk), .Q(q0));
  wire z1;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY16")) u1 (.A(d1), .Z(z1));
  FD1S3AX #(.GSR("DISABLED")) f1 (.D(z1), .CK(clk), .Q(q1));
endmodule
