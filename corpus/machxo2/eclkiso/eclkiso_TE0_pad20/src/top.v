module top (ec0, din, q);
  input ec0, din;
  output q;
  wire gnd_0; assign gnd_0 = 1'b0; wire eo0, dv0, dx0;
  ECLKSYNCA ue0 (.ECLKI(ec0), .STOP(gnd_0), .ECLKO(eo0));
  CLKDIVC #(.DIV("4.0"), .GSR("ENABLED")) uc0 (.CLKI(eo0), .RST(gnd_0), .CDIV1(dv0), .CDIVX(dx0));
  wire a, b;
  FD1S3AX #(.GSR("DISABLED")) s0_1 (.D(din), .CK(dx0), .Q(a));
  FD1S3AX #(.GSR("DISABLED")) s0_2 (.D(a), .CK(dx0), .Q(b));
  assign q = b;
endmodule
