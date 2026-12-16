module top (clk, din, dout);
  input clk, din;
  output dout;
  wire dz;
  wire gnd; assign gnd = 1'b0;
  wire e0, s0;
  ECLKSYNCA u_e0 (.ECLKI(clk), .STOP(gnd), .ECLKO(e0));
  CLKDIVC #(.DIV("2.0"), .GSR("ENABLED")) u_c0 (.CLKI(e0), .RST(gnd), .CDIV1(), .CDIVX(s0));
  DELAYD u_d (.A(din), .DEL0(1'b0), .DEL1(1'b0), .DEL2(1'b0), .DEL3(1'b0), .DEL4(1'b0), .Z(dz));
  wire [3:0] q;
  IDDRX2E u_i (.D(dz), .ECLK(e0), .SCLK(s0), .RST(gnd), .ALIGNWD(gnd), .Q0(q[0]), .Q1(q[1]), .Q2(q[2]), .Q3(q[3]));
  reg r; always @(posedge s0) r <= ^q;
  assign dout = r;
endmodule
