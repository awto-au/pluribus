module top (clk, din_0, din_1, din_2, din_3, dout_0, dout_1, dout_2, dout_3);
  input clk;
  input din_0, din_1, din_2, din_3;
  output dout_0, dout_1, dout_2, dout_3;
  FD1S3AX #(.GSR("DISABLED")) f_0 (.D(din_0), .CK(clk), .Q(dout_0));
  FD1S3AX #(.GSR("DISABLED")) f_1 (.D(din_1), .CK(clk), .Q(dout_1));
  FD1S3AX #(.GSR("DISABLED")) f_2 (.D(din_2), .CK(clk), .Q(dout_2));
  FD1S3AX #(.GSR("DISABLED")) f_3 (.D(din_3), .CK(clk), .Q(dout_3));
endmodule
