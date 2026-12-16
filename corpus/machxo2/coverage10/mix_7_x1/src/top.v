module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_tx0_in; assign wuart_tx0_in = base0 ^ {8{i0}};
  wire uart_tx0_o, uart_tx0_b; uart_tx #(.DIV(4)) uart_tx0 (.clk(clk), .d(wuart_tx0_in), .go(i0), .tx(uart_tx0_o), .busy(uart_tx0_b));
  wire [7:0] uart_tx0_n; assign uart_tx0_n = {uart_tx0_o,uart_tx0_b,wuart_tx0_in[5:0]};
  wire [7:0] wuart_rx0_in; assign wuart_rx0_in = uart_tx0_n ^ {8{i1}};
  wire [7:0] uart_rx0_d; wire uart_rx0_v; uart_rx #(.DIV(4)) uart_rx0 (.clk(clk), .rx(i2), .d(uart_rx0_d), .v(uart_rx0_v));
  wire [7:0] uart_rx0_n; assign uart_rx0_n = uart_rx0_d;
  wire [7:0] wspi_m0_in; assign wspi_m0_in = uart_rx0_n ^ {8{i2}};
  wire spi_m0_s, spi_m0_m, spi_m0_c; wire [7:0] spi_m0_q; spi_m spi_m0 (.clk(clk), .d(wspi_m0_in), .go(i2), .miso(i1), .sck(spi_m0_s), .mosi(spi_m0_m), .cs(spi_m0_c), .q(spi_m0_q));
  wire [7:0] spi_m0_n; assign spi_m0_n = spi_m0_q;
  wire [7:0] wi2c_bb0_in; assign wi2c_bb0_in = spi_m0_n ^ {8{i0}};
  wire i2c_bb0_scl, i2c_bb0_sda; wire [7:0] i2c_bb0_q; i2c_bb i2c_bb0 (.clk(clk), .d(wi2c_bb0_in), .go(i0), .sdai(i1), .scl(i2c_bb0_scl), .sdao(i2c_bb0_sda), .q(i2c_bb0_q));
  wire [7:0] i2c_bb0_n; assign i2c_bb0_n = i2c_bb0_q;
  wire [7:0] wfifo0_in; assign wfifo0_in = i2c_bb0_n ^ {8{i1}};
  wire [7:0] fifo0_d; wire fifo0_f, fifo0_e; fifo #(.AW(6)) fifo0 (.clk(clk), .di(wfifo0_in), .we(i1), .re(i2), .dout(fifo0_d), .full(fifo0_f), .empty(fifo0_e));
  wire [7:0] fifo0_n; assign fifo0_n = fifo0_d;
  wire [7:0] wpwm0_in; assign wpwm0_in = fifo0_n ^ {8{i2}};
  wire pwm0_o; pwm pwm0 (.clk(clk), .duty(wpwm0_in), .o(pwm0_o));
  wire [7:0] pwm0_n; assign pwm0_n = {8{pwm0_o}}^wpwm0_in;
  wire [7:0] wcrc160_in; assign wcrc160_in = pwm0_n ^ {8{i0}};
  wire [15:0] crc160_c; crc16 crc160 (.clk(clk), .d(wcrc160_in), .v(i0), .crc(crc160_c));
  wire [7:0] crc160_n; assign crc160_n = crc160_c[7:0];
  wire [7:0] wfsm0_in; assign wfsm0_in = crc160_n ^ {8{i1}};
  wire [2:0] fsm0_st; wire fsm0_y; fsm fsm0 (.clk(clk), .a(wfsm0_in[0]), .b(wfsm0_in[1]), .st(fsm0_st), .y(fsm0_y));
  wire [7:0] fsm0_n; assign fsm0_n = {fsm0_st,wfsm0_in[4:0]};
  wire [7:0] wbin2bcd0_in; assign wbin2bcd0_in = fsm0_n ^ {8{i2}};
  wire [11:0] bin2bcd0_bcd; bin2bcd bin2bcd0 (.clk(clk), .b(wbin2bcd0_in), .bcd(bin2bcd0_bcd));
  wire [7:0] bin2bcd0_n; assign bin2bcd0_n = bin2bcd0_bcd[7:0];
  assign o0 = uart_tx0_o;
  assign o1 = uart_tx0_b;
  assign o2 = uart_rx0_v;
  assign o3 = spi_m0_s;
  assign o4 = spi_m0_m;
  assign o5 = spi_m0_c;
  assign o6 = i2c_bb0_scl;
  assign o7 = i2c_bb0_sda;
  assign o8 = fifo0_f;
  assign o9 = fifo0_e;
  assign o10 = pwm0_o;
  assign o11 = crc160_c[0] ^ crc160_c[7] ^ crc160_c[15] ^ fsm0_y ^ bin2bcd0_bcd[0] ^ bin2bcd0_bcd[5] ^ bin2bcd0_bcd[11];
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

module pwm (input clk, input [7:0] duty, output reg o);
  reg [7:0] c = 0; always @(posedge clk) begin c <= c + 1; o <= (c < duty); end
endmodule

module crc16 (input clk, input [7:0] d, input v, output reg [15:0] crc);
  integer i; reg [15:0] c;
  always @(posedge clk) if (v) begin c = crc; for (i = 0; i < 8; i = i + 1) c = (c[15] ^ d[i]) ? {c[14:0], 1'b0} ^ 16'h1021 : {c[14:0], 1'b0}; crc <= c; end
endmodule

module fsm (input clk, input a, input b, output reg [2:0] st, output y);
  always @(posedge clk) case (st)
    0: st <= a ? 1 : 0; 1: st <= b ? 2 : (a ? 1 : 0); 2: st <= a ? 3 : 4; 3: st <= b ? 5 : 2; 4: st <= a ^ b ? 5 : 0; 5: st <= 6; 6: st <= a ? 7 : 0; default: st <= 0;
  endcase
  assign y = (st == 5) | (st == 7);
endmodule

module bin2bcd (input clk, input [7:0] b, output reg [11:0] bcd);
  integer i; reg [19:0] t;
  always @(posedge clk) begin t = {12'b0, b}; for (i = 0; i < 8; i = i + 1) begin
    if (t[11:8] >= 5) t[11:8] = t[11:8] + 3; if (t[15:12] >= 5) t[15:12] = t[15:12] + 3; if (t[19:16] >= 5) t[19:16] = t[19:16] + 3; t = t << 1; end bcd <= t[19:8]; end
endmodule
