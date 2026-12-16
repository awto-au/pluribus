module top (clk, clk2, din0, din1, dout);
  input clk, clk2, din0, din1;
  output dout;
  wire [7:0] a_q, b_q;
  wire gnd; assign gnd = 1'b0;
  wire e0, s0;
  ECLKSYNCA u_e0 (.ECLKI(clk), .STOP(gnd), .ECLKO(e0));
  CLKDIVC #(.DIV("2.0"), .GSR("ENABLED")) u_c0 (.CLKI(e0), .RST(gnd), .CDIV1(), .CDIVX(s0));
  wire e1, s1;
  ECLKSYNCA u_e1 (.ECLKI(clk2), .STOP(gnd), .ECLKO(e1));
  CLKDIVC #(.DIV("2.0"), .GSR("ENABLED")) u_c1 (.CLKI(e1), .RST(gnd), .CDIV1(), .CDIVX(s1));
  IDDRX2E u0 (.D(din0), .ECLK(e0), .SCLK(s0), .RST(gnd), .ALIGNWD(gnd), .Q0(a_q[0]), .Q1(a_q[1]), .Q2(a_q[2]), .Q3(a_q[3]));
  IDDRX2E u1 (.D(din1), .ECLK(e1), .SCLK(s1), .RST(gnd), .ALIGNWD(gnd), .Q0(b_q[0]), .Q1(b_q[1]), .Q2(b_q[2]), .Q3(b_q[3]));
  reg ra, rb; always @(posedge s0) ra <= ^a_q; always @(posedge s1) rb <= ^b_q;
  assign dout = ra ^ rb;
endmodule
