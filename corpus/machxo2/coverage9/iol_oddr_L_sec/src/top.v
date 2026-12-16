module top (clk, d0, d1, d2, d3, d4, d5, d6, d7, rst, o0, o1, o2, o3);
  input clk, d0, d1, d2, d3, d4, d5, d6, d7, rst;
  output o0, o1, o2, o3;
  ODDRXE u0 (.D0(d0), .D1(d4), .SCLK(clk), .RST(rst), .Q(o0));
  ODDRXE u1 (.D0(d1), .D1(d5), .SCLK(clk), .RST(rst), .Q(o1));
  ODDRXE u2 (.D0(d2), .D1(d6), .SCLK(clk), .RST(rst), .Q(o2));
  ODDRXE u3 (.D0(d3), .D1(d7), .SCLK(clk), .RST(rst), .Q(o3));
endmodule
