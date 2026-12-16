module top (clk, din, dout);
  input clk, din;
  output dout;
  reg [47:0] l; always @(posedge clk) l <= {l[46:0], l[47] ^ l[28] ^ l[26] ^ l[0] ^ din};
  wire [8:0] u0_oa, u0_ob;
  DP8KC #(.DATA_WIDTH_A(9), .DATA_WIDTH_B(9), .REGMODE_A("NOREG"), .REGMODE_B("NOREG"), .CSDECODE_A("0b000"), .CSDECODE_B("0b000"), .WRITEMODE_A("READBEFOREWRITE"), .WRITEMODE_B("READBEFOREWRITE"), .RESETMODE("ASYNC"), .GSR("DISABLED")) u0 (.CEA(1'b1), .OCEA(1'b1), .CLKA(clk), .WEA(l[1]), .CSA0(1'b0), .CSA1(1'b0), .CSA2(1'b0), .RSTA(l[2]), .CEB(1'b1), .OCEB(1'b1), .CLKB(clk), .WEB(l[3]), .CSB0(1'b0), .CSB1(1'b0), .CSB2(1'b0), .RSTB(l[4]), .DIA0(l[5]), .DIA1(l[6]), .DIA2(l[7]), .DIA3(l[8]), .DIA4(l[9]), .DIA5(l[10]), .DIA6(l[11]), .DIA7(l[12]), .DIA8(l[13]), .DIB0(l[15]), .DIB1(l[16]), .DIB2(l[17]), .DIB3(l[18]), .DIB4(l[19]), .DIB5(l[20]), .DIB6(l[21]), .DIB7(l[22]), .DIB8(l[23]), .ADA0(l[25]), .ADA1(l[26]), .ADA2(l[27]), .ADA3(l[28]), .ADA4(l[29]), .ADA5(l[30]), .ADA6(l[31]), .ADA7(l[32]), .ADA8(l[33]), .ADA9(l[34]), .ADA10(l[35]), .ADA11(l[36]), .ADA12(l[37]), .ADB0(l[8]), .ADB1(l[10]), .ADB2(l[12]), .ADB3(l[14]), .ADB4(l[16]), .ADB5(l[18]), .ADB6(l[20]), .ADB7(l[22]), .ADB8(l[24]), .ADB9(l[26]), .ADB10(l[28]), .ADB11(l[30]), .ADB12(l[32]), .DOA0(u0_oa[0]), .DOA1(u0_oa[1]), .DOA2(u0_oa[2]), .DOA3(u0_oa[3]), .DOA4(u0_oa[4]), .DOA5(u0_oa[5]), .DOA6(u0_oa[6]), .DOA7(u0_oa[7]), .DOA8(u0_oa[8]), .DOB0(u0_ob[0]), .DOB1(u0_ob[1]), .DOB2(u0_ob[2]), .DOB3(u0_ob[3]), .DOB4(u0_ob[4]), .DOB5(u0_ob[5]), .DOB6(u0_ob[6]), .DOB7(u0_ob[7]), .DOB8(u0_ob[8]));
  reg r; always @(posedge clk) r <= (^u0_oa) ^ (^u0_ob);
  assign dout = r;
endmodule
