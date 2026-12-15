module top (clk, din, dout);
  input clk, din;
  output dout;
  wire gnd = 1'b0;
  wire eclk_w, sclk_w;
  reg [7:0] s;
  always @(posedge clk) s <= {s[6:0], din};
  ECLKSYNCA u_eclk (.ECLKI(clk), .STOP(gnd), .ECLKO(eclk_w));
  CLKDIVC #(.DIV("4.0"), .GSR("ENABLED")) u_div (.CLKI(eclk_w), .RST(gnd), .CDIV1(), .CDIVX(sclk_w));
  ODDRX4B u0 (.D0(s[0]), .D1(s[1]), .D2(s[2]), .D3(s[3]), .D4(s[4]), .D5(s[5]), .D6(s[6]), .D7(s[7]), .ECLK(eclk_w), .SCLK(sclk_w), .RST(gnd), .Q(dout));
endmodule
