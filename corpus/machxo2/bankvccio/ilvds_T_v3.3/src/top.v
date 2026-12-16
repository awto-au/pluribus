module top (input clk, input pad_p, input pad_n, output out0);
  wire rx;
  ILVDS u0 (.A(pad_p), .AN(pad_n), .Z(rx));
  reg r; always @(posedge clk) r <= rx;
  assign out0 = r;
endmodule
