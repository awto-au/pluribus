module top (clk, ce, cd, sc, d0, d1, d2, d3, q0, q1, q2, q3);
  input clk, ce, cd, sc, d0, d1, d2, d3;
  output q0, q1, q2, q3;
  wire m0;
  IFS1P3DX u0 (.D(d0), .SP(ce), .SCLK(clk), .CD(cd), .Q(m0));
  OFS1P3DX w0 (.D(m0), .SP(ce), .SCLK(clk), .CD(cd), .Q(q0));
  OFS1P3DX w1 (.D(d1), .SP(ce), .SCLK(clk), .CD(cd), .Q(q1));
  wire m2;
  IFS1P3DX u2 (.D(d2), .SP(ce), .SCLK(clk), .CD(cd), .Q(m2));
  OFS1P3DX w2 (.D(m2), .SP(ce), .SCLK(clk), .CD(cd), .Q(q2));
  OFS1P3DX w3 (.D(d3), .SP(ce), .SCLK(clk), .CD(cd), .Q(q3));
endmodule
