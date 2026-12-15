module top (clk,
  din_0_0, din_1_0, din_2_0, din_3_0, din_4_0, din_5_0, din_6_0, din_7_0,
  dout_0_0, dout_0_1, dout_1_0, dout_1_1, dout_2_0, dout_2_1, dout_3_0, dout_3_1, dout_4_0, dout_4_1, dout_5_0, dout_5_1, dout_6_0, dout_6_1, dout_7_0, dout_7_1);
  input clk;
  input din_0_0, din_1_0, din_2_0, din_3_0, din_4_0, din_5_0, din_6_0, din_7_0;
  output dout_0_0, dout_0_1, dout_1_0, dout_1_1, dout_2_0, dout_2_1, dout_3_0, dout_3_1, dout_4_0, dout_4_1, dout_5_0, dout_5_1, dout_6_0, dout_6_1, dout_7_0, dout_7_1;
  wire m_0_0, m_0_1;
  IDDRXE u_0 (.D(din_0_0), .SCLK(clk), .RST(1'b0), .Q0(m_0_0), .Q1(m_0_1));
  FD1S3AX #(.GSR("DISABLED")) f1_0 (.D(m_0_0), .CK(clk), .Q(dout_0_0));
  FD1S3AX #(.GSR("DISABLED")) f2_0 (.D(m_0_1), .CK(clk), .Q(dout_0_1));
  wire m_1_0, m_1_1;
  IDDRXE u_1 (.D(din_1_0), .SCLK(clk), .RST(1'b0), .Q0(m_1_0), .Q1(m_1_1));
  FD1S3AX #(.GSR("DISABLED")) f1_1 (.D(m_1_0), .CK(clk), .Q(dout_1_0));
  FD1S3AX #(.GSR("DISABLED")) f2_1 (.D(m_1_1), .CK(clk), .Q(dout_1_1));
  wire m_2_0, m_2_1;
  IDDRXE u_2 (.D(din_2_0), .SCLK(clk), .RST(1'b0), .Q0(m_2_0), .Q1(m_2_1));
  FD1S3AX #(.GSR("DISABLED")) f1_2 (.D(m_2_0), .CK(clk), .Q(dout_2_0));
  FD1S3AX #(.GSR("DISABLED")) f2_2 (.D(m_2_1), .CK(clk), .Q(dout_2_1));
  wire m_3_0, m_3_1;
  IDDRXE u_3 (.D(din_3_0), .SCLK(clk), .RST(1'b0), .Q0(m_3_0), .Q1(m_3_1));
  FD1S3AX #(.GSR("DISABLED")) f1_3 (.D(m_3_0), .CK(clk), .Q(dout_3_0));
  FD1S3AX #(.GSR("DISABLED")) f2_3 (.D(m_3_1), .CK(clk), .Q(dout_3_1));
  wire m_4_0, m_4_1;
  IDDRXE u_4 (.D(din_4_0), .SCLK(clk), .RST(1'b0), .Q0(m_4_0), .Q1(m_4_1));
  FD1S3AX #(.GSR("DISABLED")) f1_4 (.D(m_4_0), .CK(clk), .Q(dout_4_0));
  FD1S3AX #(.GSR("DISABLED")) f2_4 (.D(m_4_1), .CK(clk), .Q(dout_4_1));
  wire m_5_0, m_5_1;
  IDDRXE u_5 (.D(din_5_0), .SCLK(clk), .RST(1'b0), .Q0(m_5_0), .Q1(m_5_1));
  FD1S3AX #(.GSR("DISABLED")) f1_5 (.D(m_5_0), .CK(clk), .Q(dout_5_0));
  FD1S3AX #(.GSR("DISABLED")) f2_5 (.D(m_5_1), .CK(clk), .Q(dout_5_1));
  wire m_6_0, m_6_1;
  IDDRXE u_6 (.D(din_6_0), .SCLK(clk), .RST(1'b0), .Q0(m_6_0), .Q1(m_6_1));
  FD1S3AX #(.GSR("DISABLED")) f1_6 (.D(m_6_0), .CK(clk), .Q(dout_6_0));
  FD1S3AX #(.GSR("DISABLED")) f2_6 (.D(m_6_1), .CK(clk), .Q(dout_6_1));
  wire m_7_0, m_7_1;
  IDDRXE u_7 (.D(din_7_0), .SCLK(clk), .RST(1'b0), .Q0(m_7_0), .Q1(m_7_1));
  FD1S3AX #(.GSR("DISABLED")) f1_7 (.D(m_7_0), .CK(clk), .Q(dout_7_0));
  FD1S3AX #(.GSR("DISABLED")) f2_7 (.D(m_7_1), .CK(clk), .Q(dout_7_1));
endmodule
