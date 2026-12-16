module top (clk, a, b, c, d, e, f, qx, qy);
  input clk, a, b, c, d, e, f;
  output qx, qy;
  wire x, y, qx, qy;
  LUT4 #(.init(16'h6996)) l0 (.A(a), .B(b), .C(c), .D(d), .Z(x));
  LUT4 #(.init(16'h9669)) l1 (.A(c), .B(d), .C(e), .D(f), .Z(y));
  FD1S3AX #(.GSR("DISABLED")) g0 (.D(y), .CK(clk), .Q(qx));
  FD1S3AX #(.GSR("DISABLED")) g1 (.D(y), .CK(nclk), .Q(qy));
  wire nclk; assign nclk = ~clk;
endmodule
