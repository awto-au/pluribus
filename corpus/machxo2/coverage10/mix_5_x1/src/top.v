module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wfifo0_in; assign wfifo0_in = base0 ^ {8{i0}};
  wire [7:0] fifo0_d; wire fifo0_f, fifo0_e; fifo #(.AW(6)) fifo0 (.clk(clk), .di(wfifo0_in), .we(i0), .re(i1), .dout(fifo0_d), .full(fifo0_f), .empty(fifo0_e));
  wire [7:0] fifo0_n; assign fifo0_n = fifo0_d;
  wire [7:0] wuart_tx0_in; assign wuart_tx0_in = fifo0_n ^ {8{i1}};
  wire uart_tx0_o, uart_tx0_b; uart_tx #(.DIV(4)) uart_tx0 (.clk(clk), .d(wuart_tx0_in), .go(i1), .tx(uart_tx0_o), .busy(uart_tx0_b));
  wire [7:0] uart_tx0_n; assign uart_tx0_n = {uart_tx0_o,uart_tx0_b,wuart_tx0_in[5:0]};
  wire [7:0] wuart_rx0_in; assign wuart_rx0_in = uart_tx0_n ^ {8{i2}};
  wire [7:0] uart_rx0_d; wire uart_rx0_v; uart_rx #(.DIV(4)) uart_rx0 (.clk(clk), .rx(i0), .d(uart_rx0_d), .v(uart_rx0_v));
  wire [7:0] uart_rx0_n; assign uart_rx0_n = uart_rx0_d;
  wire [7:0] wspi_m0_in; assign wspi_m0_in = uart_rx0_n ^ {8{i0}};
  wire spi_m0_s, spi_m0_m, spi_m0_c; wire [7:0] spi_m0_q; spi_m spi_m0 (.clk(clk), .d(wspi_m0_in), .go(i0), .miso(i2), .sck(spi_m0_s), .mosi(spi_m0_m), .cs(spi_m0_c), .q(spi_m0_q));
  wire [7:0] spi_m0_n; assign spi_m0_n = spi_m0_q;
  assign o0 = fifo0_f;
  assign o1 = fifo0_e;
  assign o2 = uart_tx0_o;
  assign o3 = uart_tx0_b;
  assign o4 = uart_rx0_v;
  assign o5 = spi_m0_s;
  assign o6 = spi_m0_m;
  assign o7 = spi_m0_c;
endmodule

module fifo #(parameter AW = 6) (input clk, input [7:0] di, input we, input re, output reg [7:0] dout, output full, output empty);
  reg [7:0] mem [0:(1<<AW)-1]; reg [AW:0] wp = 0, rp = 0;
  assign full = (wp[AW-1:0] == rp[AW-1:0]) && (wp[AW] != rp[AW]); assign empty = (wp == rp);
  always @(posedge clk) begin
    if (we && !full) begin mem[wp[AW-1:0]] <= di; wp <= wp + 1; end
    if (re && !empty) begin dout <= mem[rp[AW-1:0]]; rp <= rp + 1; end
  end
endmodule

module uart_tx #(parameter DIV = 8) (input clk, input [7:0] d, input go, output reg tx, output reg busy);
  reg [15:0] cnt = 0; reg [3:0] n = 0; reg [9:0] sh = 10'h3ff;
  always @(posedge clk) begin
    if (!busy) begin tx <= 1; if (go) begin sh <= {1'b1, d, 1'b0}; busy <= 1; n <= 0; cnt <= 0; end end
    else if (cnt == DIV - 1) begin cnt <= 0; tx <= sh[0]; sh <= {1'b1, sh[9:1]}; n <= n + 1; if (n == 10) busy <= 0; end
    else cnt <= cnt + 1;
  end
endmodule

module uart_rx #(parameter DIV = 8) (input clk, input rx, output reg [7:0] d, output reg v);
  reg [15:0] cnt = 0; reg [3:0] n = 0; reg run = 0; reg [7:0] sh = 0;
  always @(posedge clk) begin
    v <= 0;
    if (!run) begin if (!rx) begin run <= 1; cnt <= DIV / 2; n <= 0; end end
    else if (cnt == DIV - 1) begin cnt <= 0; n <= n + 1; if (n == 9) begin run <= 0; d <= sh; v <= 1; end else sh <= {rx, sh[7:1]}; end
    else cnt <= cnt + 1;
  end
endmodule

module spi_m (input clk, input [7:0] d, input go, input miso, output reg sck, output reg mosi, output reg cs, output reg [7:0] q);
  reg [3:0] n = 0; reg [7:0] sh = 0; reg [2:0] dv = 0; reg run = 0;
  always @(posedge clk) begin
    dv <= dv + 1;
    if (!run) begin cs <= 1; sck <= 0; if (go) begin run <= 1; sh <= d; n <= 0; cs <= 0; end end
    else if (dv == 7) begin sck <= ~sck; if (!sck) begin mosi <= sh[7]; end else begin sh <= {sh[6:0], miso}; n <= n + 1; if (n == 7) begin run <= 0; q <= {sh[6:0], miso}; end end end
  end
endmodule
