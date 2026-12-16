module top (clk, ck2, lock, oclk);
  input clk, ck2;
  output lock, oclk;
  wire gnd; assign gnd = 1'b0;
  wire vcc; assign vcc = 1'b1;
  wire e0, del;
  assign e0 = clk;
  DQSDLLC u_dll (.CLK(e0), .RST(gnd), .UDDCNTLN(vcc), .FREEZE(gnd), .DQSDEL(del), .LOCK(lock));
  DLLDELC u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(oclk));
endmodule
