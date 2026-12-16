module top (clk, ck2, lock, oclk);
  input clk, ck2;
  output lock, oclk;
  wire rst, udd, frz;
  assign rst = 1'b0;
  assign udd = 1'b1;
  assign frz = 1'b0;
  wire del, dq;
  DQSDLLC #(.DEL_ADJ("PLUS"), .DEL_VAL(0), .LOCK_SENSITIVITY("LOW"), .FIN("100"), .FORCE_MAX_DELAY("NO"), .GSR("ENABLED")) u_dll (.CLK(clk), .RST(rst), .UDDCNTLN(udd), .FREEZE(frz), .DQSDEL(del), .LOCK(lock));
  DLLDELC #(.DEL_ADJ("PLUS"), .DEL_VAL(0)) u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(dq));
  wire gnd; assign gnd = 1'b0;
  wire e0, s0;
  ECLKSYNCA u_e (.ECLKI(dq), .STOP(gnd), .ECLKO(e0));
  CLKDIVC #(.DIV("2.0"), .GSR("ENABLED")) u_c (.CLKI(e0), .RST(gnd), .CDIV1(), .CDIVX(s0));
  assign oclk = s0;
endmodule
