module top (clk, ce, i0, i1, o0, o1, q0, q1, p0, p1);
  input clk, ce, i0, i1, o0, o1;
  output q0, q1, p0, p1;
  wire w0, w1;
  IFS1P3DX a0 (.D(i0), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(w0));
  IFS1P3DX a1 (.D(i1), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(w1));
  reg r0, r1, r2, r3;
  always @(posedge clk) begin r0 <= w0; r1 <= w1; r2 <= o0; r3 <= o1; end
  assign q0 = r0;
  assign q1 = r1;
  OFS1P3DX b0 (.D(r2), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(p0));
  OFS1P3DX b1 (.D(r3), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(p1));
endmodule
