module top (ec0, din, q, lock, oclk, ck2);
  input ec0, din, ck2;
  output q, lock, oclk;
  wire gnd_0; assign gnd_0 = 1'b0; wire vcc_0; assign vcc_0 = 1'b1; wire eo0, dv0, dx0, src;
  ECLKBRIDGECS ub (.CLK0(ec0), .CLK1(ec0), .SEL(gnd_0), .ECSOUT(src));
  ECLKSYNCA ue0 (.ECLKI(src), .STOP(gnd_0), .ECLKO(eo0));
  wire b; assign b = din;
  wire qr;
  FD1S3AX #(.GSR("DISABLED")) s2_1 (.D(din), .CK(eo0), .Q(qr));
  assign q = qr ^ b;
  assign lock = 1'b0; assign oclk = 1'b0;
endmodule
