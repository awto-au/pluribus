module top (clk, ck2, lock, oclk, rst, udd, frz);
  input clk, ck2, rst, udd, frz;
  output lock, oclk;
  wire del, dq;
  DQSDLLC #(.DEL_ADJ("PLUS"), .DEL_VAL(0), .LOCK_SENSITIVITY("LOW"), .FIN("100"), .FORCE_MAX_DELAY("NO"), .GSR("ENABLED")) u_dll (.CLK(clk), .RST(rst), .UDDCNTLN(udd), .FREEZE(frz), .DQSDEL(del), .LOCK(lock));
  DLLDELC #(.DEL_ADJ("PLUS"), .DEL_VAL(0)) u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(dq));
  assign oclk = dq;
endmodule
