module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wbin2bcd0_in; assign wbin2bcd0_in = base0 ^ {8{i0}};
  wire [11:0] bin2bcd0_bcd; bin2bcd bin2bcd0 (.clk(clk), .b(wbin2bcd0_in), .bcd(bin2bcd0_bcd));
  wire [7:0] bin2bcd0_n; assign bin2bcd0_n = bin2bcd0_bcd[7:0];
  wire [7:0] wi2c_bb0_in; assign wi2c_bb0_in = bin2bcd0_n ^ {8{i1}};
  wire i2c_bb0_scl, i2c_bb0_sda; wire [7:0] i2c_bb0_q; i2c_bb i2c_bb0 (.clk(clk), .d(wi2c_bb0_in), .go(i1), .sdai(i2), .scl(i2c_bb0_scl), .sdao(i2c_bb0_sda), .q(i2c_bb0_q));
  wire [7:0] i2c_bb0_n; assign i2c_bb0_n = i2c_bb0_q;
  wire [7:0] wfifo0_in; assign wfifo0_in = i2c_bb0_n ^ {8{i2}};
  wire [7:0] fifo0_d; wire fifo0_f, fifo0_e; fifo #(.AW(6)) fifo0 (.clk(clk), .di(wfifo0_in), .we(i2), .re(i0), .dout(fifo0_d), .full(fifo0_f), .empty(fifo0_e));
  wire [7:0] fifo0_n; assign fifo0_n = fifo0_d;
  wire [7:0] wcrc160_in; assign wcrc160_in = fifo0_n ^ {8{i0}};
  wire [15:0] crc160_c; crc16 crc160 (.clk(clk), .d(wcrc160_in), .v(i0), .crc(crc160_c));
  wire [7:0] crc160_n; assign crc160_n = crc160_c[7:0];
  wire [7:0] base1; assign base1 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wbin2bcd1_in; assign wbin2bcd1_in = base1 ^ {8{i1}};
  wire [11:0] bin2bcd1_bcd; bin2bcd bin2bcd1 (.clk(clk), .b(wbin2bcd1_in), .bcd(bin2bcd1_bcd));
  wire [7:0] bin2bcd1_n; assign bin2bcd1_n = bin2bcd1_bcd[7:0];
  wire [7:0] wi2c_bb1_in; assign wi2c_bb1_in = bin2bcd1_n ^ {8{i2}};
  wire i2c_bb1_scl, i2c_bb1_sda; wire [7:0] i2c_bb1_q; i2c_bb i2c_bb1 (.clk(clk), .d(wi2c_bb1_in), .go(i1), .sdai(i2), .scl(i2c_bb1_scl), .sdao(i2c_bb1_sda), .q(i2c_bb1_q));
  wire [7:0] i2c_bb1_n; assign i2c_bb1_n = i2c_bb1_q;
  wire [7:0] wfifo1_in; assign wfifo1_in = i2c_bb1_n ^ {8{i0}};
  wire [7:0] fifo1_d; wire fifo1_f, fifo1_e; fifo #(.AW(7)) fifo1 (.clk(clk), .di(wfifo1_in), .we(i2), .re(i0), .dout(fifo1_d), .full(fifo1_f), .empty(fifo1_e));
  wire [7:0] fifo1_n; assign fifo1_n = fifo1_d;
  wire [7:0] wcrc161_in; assign wcrc161_in = fifo1_n ^ {8{i1}};
  wire [15:0] crc161_c; crc16 crc161 (.clk(clk), .d(wcrc161_in), .v(i0), .crc(crc161_c));
  wire [7:0] crc161_n; assign crc161_n = crc161_c[7:0];
  wire [7:0] base2; assign base2 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wbin2bcd2_in; assign wbin2bcd2_in = base2 ^ {8{i2}};
  wire [11:0] bin2bcd2_bcd; bin2bcd bin2bcd2 (.clk(clk), .b(wbin2bcd2_in), .bcd(bin2bcd2_bcd));
  wire [7:0] bin2bcd2_n; assign bin2bcd2_n = bin2bcd2_bcd[7:0];
  wire [7:0] wi2c_bb2_in; assign wi2c_bb2_in = bin2bcd2_n ^ {8{i0}};
  wire i2c_bb2_scl, i2c_bb2_sda; wire [7:0] i2c_bb2_q; i2c_bb i2c_bb2 (.clk(clk), .d(wi2c_bb2_in), .go(i1), .sdai(i2), .scl(i2c_bb2_scl), .sdao(i2c_bb2_sda), .q(i2c_bb2_q));
  wire [7:0] i2c_bb2_n; assign i2c_bb2_n = i2c_bb2_q;
  wire [7:0] wfifo2_in; assign wfifo2_in = i2c_bb2_n ^ {8{i1}};
  wire [7:0] fifo2_d; wire fifo2_f, fifo2_e; fifo #(.AW(8)) fifo2 (.clk(clk), .di(wfifo2_in), .we(i2), .re(i0), .dout(fifo2_d), .full(fifo2_f), .empty(fifo2_e));
  wire [7:0] fifo2_n; assign fifo2_n = fifo2_d;
  wire [7:0] wcrc162_in; assign wcrc162_in = fifo2_n ^ {8{i2}};
  wire [15:0] crc162_c; crc16 crc162 (.clk(clk), .d(wcrc162_in), .v(i0), .crc(crc162_c));
  wire [7:0] crc162_n; assign crc162_n = crc162_c[7:0];
  assign o0 = bin2bcd0_bcd[0];
  assign o1 = bin2bcd0_bcd[5];
  assign o2 = bin2bcd0_bcd[11];
  assign o3 = i2c_bb0_scl;
  assign o4 = i2c_bb0_sda;
  assign o5 = fifo0_f;
  assign o6 = fifo0_e;
  assign o7 = crc160_c[0];
  assign o8 = crc160_c[7];
  assign o9 = crc160_c[15];
  assign o10 = bin2bcd1_bcd[0];
  assign o11 = bin2bcd1_bcd[5] ^ bin2bcd1_bcd[11] ^ i2c_bb1_scl ^ i2c_bb1_sda ^ fifo1_f ^ fifo1_e ^ crc161_c[0] ^ crc161_c[7] ^ crc161_c[15] ^ bin2bcd2_bcd[0] ^ bin2bcd2_bcd[5] ^ bin2bcd2_bcd[11] ^ i2c_bb2_scl ^ i2c_bb2_sda ^ fifo2_f ^ fifo2_e ^ crc162_c[0] ^ crc162_c[7] ^ crc162_c[15];
endmodule

module bin2bcd (input clk, input [7:0] b, output reg [11:0] bcd);
  integer i; reg [19:0] t;
  always @(posedge clk) begin t = {12'b0, b}; for (i = 0; i < 8; i = i + 1) begin
    if (t[11:8] >= 5) t[11:8] = t[11:8] + 3; if (t[15:12] >= 5) t[15:12] = t[15:12] + 3; if (t[19:16] >= 5) t[19:16] = t[19:16] + 3; t = t << 1; end bcd <= t[19:8]; end
endmodule

module i2c_bb (input clk, input [7:0] d, input go, input sdai, output reg scl, output reg sdao, output reg [7:0] q);
  reg [5:0] c = 0; reg [3:0] n = 0; reg [1:0] s = 0; reg [7:0] sh = 0;
  always @(posedge clk) begin
    c <= c + 1;
    if (c == 0) case (s)
      0: begin scl <= 1; sdao <= 1; if (go) begin sh <= d; n <= 0; s <= 1; end end
      1: begin sdao <= 0; s <= 2; end
      2: begin scl <= 0; sdao <= sh[7]; s <= 3; end
      3: begin scl <= 1; sh <= {sh[6:0], sdai}; n <= n + 1; s <= (n == 7) ? 0 : 2; if (n == 7) q <= {sh[6:0], sdai}; end
    endcase
  end
endmodule

module fifo #(parameter AW = 6) (input clk, input [7:0] di, input we, input re, output reg [7:0] dout, output full, output empty);
  reg [7:0] mem [0:(1<<AW)-1]; reg [AW:0] wp = 0, rp = 0;
  assign full = (wp[AW-1:0] == rp[AW-1:0]) && (wp[AW] != rp[AW]); assign empty = (wp == rp);
  always @(posedge clk) begin
    if (we && !full) begin mem[wp[AW-1:0]] <= di; wp <= wp + 1; end
    if (re && !empty) begin dout <= mem[rp[AW-1:0]]; rp <= rp + 1; end
  end
endmodule

module crc16 (input clk, input [7:0] d, input v, output reg [15:0] crc);
  integer i; reg [15:0] c;
  always @(posedge clk) if (v) begin c = crc; for (i = 0; i < 8; i = i + 1) c = (c[15] ^ d[i]) ? {c[14:0], 1'b0} ^ 16'h1021 : {c[14:0], 1'b0}; crc <= c; end
endmodule
