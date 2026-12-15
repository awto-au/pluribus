module top (clk,
  din_0_0, din_0_1, din_1_0, din_1_1, din_2_0, din_2_1, din_3_0, din_3_1, din_4_0, din_4_1, din_5_0, din_5_1, din_6_0, din_6_1, din_7_0, din_7_1,
  dout_0_0, dout_1_0, dout_2_0, dout_3_0, dout_4_0, dout_5_0, dout_6_0, dout_7_0);
  input clk;
  input din_0_0, din_0_1, din_1_0, din_1_1, din_2_0, din_2_1, din_3_0, din_3_1, din_4_0, din_4_1, din_5_0, din_5_1, din_6_0, din_6_1, din_7_0, din_7_1;
  output dout_0_0, dout_1_0, dout_2_0, dout_3_0, dout_4_0, dout_5_0, dout_6_0, dout_7_0;
  wire m_0_0, m_0_1;
  FD1S3AX #(.GSR("DISABLED")) f1_0 (.D(din_0_0), .CK(clk), .Q(m_0_0));
  FD1S3AX #(.GSR("DISABLED")) f2_0 (.D(din_0_1), .CK(clk), .Q(m_0_1));
  ODDRXE u_0 (.D0(m_0_0), .D1(m_0_1), .SCLK(clk), .RST(1'b0), .Q(dout_0_0));
  wire m_1_0, m_1_1;
  FD1S3AX #(.GSR("DISABLED")) f1_1 (.D(din_1_0), .CK(clk), .Q(m_1_0));
  FD1S3AX #(.GSR("DISABLED")) f2_1 (.D(din_1_1), .CK(clk), .Q(m_1_1));
  ODDRXE u_1 (.D0(m_1_0), .D1(m_1_1), .SCLK(clk), .RST(1'b0), .Q(dout_1_0));
  wire m_2_0, m_2_1;
  FD1S3AX #(.GSR("DISABLED")) f1_2 (.D(din_2_0), .CK(clk), .Q(m_2_0));
  FD1S3AX #(.GSR("DISABLED")) f2_2 (.D(din_2_1), .CK(clk), .Q(m_2_1));
  ODDRXE u_2 (.D0(m_2_0), .D1(m_2_1), .SCLK(clk), .RST(1'b0), .Q(dout_2_0));
  wire m_3_0, m_3_1;
  FD1S3AX #(.GSR("DISABLED")) f1_3 (.D(din_3_0), .CK(clk), .Q(m_3_0));
  FD1S3AX #(.GSR("DISABLED")) f2_3 (.D(din_3_1), .CK(clk), .Q(m_3_1));
  ODDRXE u_3 (.D0(m_3_0), .D1(m_3_1), .SCLK(clk), .RST(1'b0), .Q(dout_3_0));
  wire m_4_0, m_4_1;
  FD1S3AX #(.GSR("DISABLED")) f1_4 (.D(din_4_0), .CK(clk), .Q(m_4_0));
  FD1S3AX #(.GSR("DISABLED")) f2_4 (.D(din_4_1), .CK(clk), .Q(m_4_1));
  ODDRXE u_4 (.D0(m_4_0), .D1(m_4_1), .SCLK(clk), .RST(1'b0), .Q(dout_4_0));
  wire m_5_0, m_5_1;
  FD1S3AX #(.GSR("DISABLED")) f1_5 (.D(din_5_0), .CK(clk), .Q(m_5_0));
  FD1S3AX #(.GSR("DISABLED")) f2_5 (.D(din_5_1), .CK(clk), .Q(m_5_1));
  ODDRXE u_5 (.D0(m_5_0), .D1(m_5_1), .SCLK(clk), .RST(1'b0), .Q(dout_5_0));
  wire m_6_0, m_6_1;
  FD1S3AX #(.GSR("DISABLED")) f1_6 (.D(din_6_0), .CK(clk), .Q(m_6_0));
  FD1S3AX #(.GSR("DISABLED")) f2_6 (.D(din_6_1), .CK(clk), .Q(m_6_1));
  ODDRXE u_6 (.D0(m_6_0), .D1(m_6_1), .SCLK(clk), .RST(1'b0), .Q(dout_6_0));
  wire m_7_0, m_7_1;
  FD1S3AX #(.GSR("DISABLED")) f1_7 (.D(din_7_0), .CK(clk), .Q(m_7_0));
  FD1S3AX #(.GSR("DISABLED")) f2_7 (.D(din_7_1), .CK(clk), .Q(m_7_1));
  ODDRXE u_7 (.D0(m_7_0), .D1(m_7_1), .SCLK(clk), .RST(1'b0), .Q(dout_7_0));
endmodule
