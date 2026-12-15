module top (clk, din_0, din_1, din_2, din_3, dout_0, dout_1, dout_2, dout_3);
  input clk;
  input din_0, din_1, din_2, din_3;
  output dout_0, dout_1, dout_2, dout_3;
  wire dly_0;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY3")) u_0 (.A(din_0), .Z(dly_0));
  FD1S3AX #(.GSR("DISABLED")) f_0 (.D(dly_0), .CK(clk), .Q(dout_0));
  wire dly_1;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY3")) u_1 (.A(din_1), .Z(dly_1));
  FD1S3AX #(.GSR("DISABLED")) f_1 (.D(dly_1), .CK(clk), .Q(dout_1));
  wire dly_2;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY3")) u_2 (.A(din_2), .Z(dly_2));
  FD1S3AX #(.GSR("DISABLED")) f_2 (.D(dly_2), .CK(clk), .Q(dout_2));
  wire dly_3;
  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY3")) u_3 (.A(din_3), .Z(dly_3));
  FD1S3AX #(.GSR("DISABLED")) f_3 (.D(dly_3), .CK(clk), .Q(dout_3));
endmodule
