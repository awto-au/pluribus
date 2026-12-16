module top (input clk, output q0, input i0, input i1, input i2, input i3, input i4, input i5, input i6, input i7);
  reg r; always @(posedge clk) r <= i0 ^ i1 ^ i2 ^ i3 ^ i4 ^ i5 ^ i6 ^ i7;
  assign q0 = r;
endmodule
