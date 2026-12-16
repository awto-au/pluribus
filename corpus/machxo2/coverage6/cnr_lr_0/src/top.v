module top (clk,
  din_0_0, din_1_0, din_2_0, din_3_0,
  dout_0_0, dout_1_0, dout_2_0, dout_3_0);
  input clk;
  input din_0_0, din_1_0, din_2_0, din_3_0;
  output dout_0_0, dout_1_0, dout_2_0, dout_3_0;
  wire m_0_0, m_0_1;
  FD1S3AX #(.GSR("DISABLED")) f1_0 (.D(din_0_0), .CK(clk), .Q(m_0_0));
  FD1S3AX #(.GSR("DISABLED")) f2_0 (.D(m_0_0), .CK(clk), .Q(dout_0_0));
  wire m_1_0, m_1_1;
  FD1S3AX #(.GSR("DISABLED")) f1_1 (.D(din_1_0), .CK(clk), .Q(m_1_0));
  FD1S3AX #(.GSR("DISABLED")) f2_1 (.D(m_1_0), .CK(clk), .Q(dout_1_0));
  wire m_2_0, m_2_1;
  FD1S3AX #(.GSR("DISABLED")) f1_2 (.D(din_2_0), .CK(clk), .Q(m_2_0));
  FD1S3AX #(.GSR("DISABLED")) f2_2 (.D(m_2_0), .CK(clk), .Q(dout_2_0));
  wire m_3_0, m_3_1;
  FD1S3AX #(.GSR("DISABLED")) f1_3 (.D(din_3_0), .CK(clk), .Q(m_3_0));
  FD1S3AX #(.GSR("DISABLED")) f2_3 (.D(m_3_0), .CK(clk), .Q(dout_3_0));
endmodule
