module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wspi_m0_in; assign wspi_m0_in = base0 ^ {8{i0}};
  wire spi_m0_s, spi_m0_m, spi_m0_c; wire [7:0] spi_m0_q; spi_m spi_m0 (.clk(clk), .d(wspi_m0_in), .go(i0), .miso(i2), .sck(spi_m0_s), .mosi(spi_m0_m), .cs(spi_m0_c), .q(spi_m0_q));
  wire [7:0] spi_m0_n; assign spi_m0_n = spi_m0_q;
  wire [7:0] wfifo0_in; assign wfifo0_in = spi_m0_n ^ {8{i1}};
  wire [7:0] fifo0_d; wire fifo0_f, fifo0_e; fifo #(.AW(6)) fifo0 (.clk(clk), .di(wfifo0_in), .we(i1), .re(i2), .dout(fifo0_d), .full(fifo0_f), .empty(fifo0_e));
  wire [7:0] fifo0_n; assign fifo0_n = fifo0_d;
  wire [7:0] wcrc160_in; assign wcrc160_in = fifo0_n ^ {8{i2}};
  wire [15:0] crc160_c; crc16 crc160 (.clk(clk), .d(wcrc160_in), .v(i2), .crc(crc160_c));
  wire [7:0] crc160_n; assign crc160_n = crc160_c[7:0];
  assign o0 = spi_m0_s;
  assign o1 = spi_m0_m;
  assign o2 = spi_m0_c;
  assign o3 = fifo0_f;
  assign o4 = fifo0_e;
  assign o5 = crc160_c[0];
  assign o6 = crc160_c[7];
  assign o7 = crc160_c[15];
endmodule

module spi_m (input clk, input [7:0] d, input go, input miso, output reg sck, output reg mosi, output reg cs, output reg [7:0] q);
  reg [3:0] n = 0; reg [7:0] sh = 0; reg [2:0] dv = 0; reg run = 0;
  always @(posedge clk) begin
    dv <= dv + 1;
    if (!run) begin cs <= 1; sck <= 0; if (go) begin run <= 1; sh <= d; n <= 0; cs <= 0; end end
    else if (dv == 7) begin sck <= ~sck; if (!sck) begin mosi <= sh[7]; end else begin sh <= {sh[6:0], miso}; n <= n + 1; if (n == 7) begin run <= 0; q <= {sh[6:0], miso}; end end end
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
