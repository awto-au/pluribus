module top (clk, d, oe, io, q);
  input clk, d, oe;
  inout io;
  output q;
  reg d_r;
  wire ow, iw;
  always @(posedge clk) d_r <= d;
  OFS1P3DX o0 (.D(d_r), .SP(1'b1), .SCLK(clk), .CD(1'b0), .Q(ow));
  assign io = oe ? ow : 1'bz;
  IFS1P3DX i0 (.D(io), .SP(1'b1), .SCLK(clk), .CD(1'b0), .Q(iw));
  reg q_r;
  always @(posedge clk) q_r <= iw;
  assign q = q_r;
endmodule
