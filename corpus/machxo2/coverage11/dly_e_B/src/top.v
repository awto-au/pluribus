module top (clk, d0, d1, d2, d3, q0, q1, q2, q3);
  input clk, d0, d1, d2, d3;
  output q0, q1, q2, q3;
  wire z0;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY0")) u0 (.A(d0), .Z(z0));
  FD1S3AX #(.GSR("DISABLED")) f0 (.D(z0), .CK(clk), .Q(q0));
  wire z1;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY0")) u1 (.A(d1), .Z(z1));
  FD1S3AX #(.GSR("DISABLED")) f1 (.D(z1), .CK(clk), .Q(q1));
  wire z2;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY15")) u2 (.A(d2), .Z(z2));
  FD1S3AX #(.GSR("DISABLED")) f2 (.D(z2), .CK(clk), .Q(q2));
  wire z3;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY15")) u3 (.A(d3), .Z(z3));
  FD1S3AX #(.GSR("DISABLED")) f3 (.D(z3), .CK(clk), .Q(q3));
endmodule
