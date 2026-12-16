module top (clk, i0, i1, i2, o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11);
  input clk, i0, i1, i2;
  output o0, o1, o2, o3, o4, o5, o6, o7, o8, o9, o10, o11;
  wire [7:0] base0; assign base0 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_rx0_in; assign wuart_rx0_in = base0 ^ {8{i0}};
  wire [7:0] uart_rx0_d; wire uart_rx0_v; uart_rx #(.DIV(4)) uart_rx0 (.clk(clk), .rx(i1), .d(uart_rx0_d), .v(uart_rx0_v));
  wire [7:0] uart_rx0_n; assign uart_rx0_n = uart_rx0_d;
  wire [7:0] wfifo0_in; assign wfifo0_in = uart_rx0_n ^ {8{i1}};
  wire [7:0] fifo0_d; wire fifo0_f, fifo0_e; fifo #(.AW(6)) fifo0 (.clk(clk), .di(wfifo0_in), .we(i1), .re(i2), .dout(fifo0_d), .full(fifo0_f), .empty(fifo0_e));
  wire [7:0] fifo0_n; assign fifo0_n = fifo0_d;
  wire [7:0] wpwm0_in; assign wpwm0_in = fifo0_n ^ {8{i2}};
  wire pwm0_o; pwm pwm0 (.clk(clk), .duty(wpwm0_in), .o(pwm0_o));
  wire [7:0] pwm0_n; assign pwm0_n = {8{pwm0_o}}^wpwm0_in;
  wire [7:0] wbin2bcd0_in; assign wbin2bcd0_in = pwm0_n ^ {8{i0}};
  wire [11:0] bin2bcd0_bcd; bin2bcd bin2bcd0 (.clk(clk), .b(wbin2bcd0_in), .bcd(bin2bcd0_bcd));
  wire [7:0] bin2bcd0_n; assign bin2bcd0_n = bin2bcd0_bcd[7:0];
  wire [7:0] base1; assign base1 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_rx1_in; assign wuart_rx1_in = base1 ^ {8{i1}};
  wire [7:0] uart_rx1_d; wire uart_rx1_v; uart_rx #(.DIV(8)) uart_rx1 (.clk(clk), .rx(i1), .d(uart_rx1_d), .v(uart_rx1_v));
  wire [7:0] uart_rx1_n; assign uart_rx1_n = uart_rx1_d;
  wire [7:0] wfifo1_in; assign wfifo1_in = uart_rx1_n ^ {8{i2}};
  wire [7:0] fifo1_d; wire fifo1_f, fifo1_e; fifo #(.AW(7)) fifo1 (.clk(clk), .di(wfifo1_in), .we(i1), .re(i2), .dout(fifo1_d), .full(fifo1_f), .empty(fifo1_e));
  wire [7:0] fifo1_n; assign fifo1_n = fifo1_d;
  wire [7:0] wpwm1_in; assign wpwm1_in = fifo1_n ^ {8{i0}};
  wire pwm1_o; pwm pwm1 (.clk(clk), .duty(wpwm1_in), .o(pwm1_o));
  wire [7:0] pwm1_n; assign pwm1_n = {8{pwm1_o}}^wpwm1_in;
  wire [7:0] wbin2bcd1_in; assign wbin2bcd1_in = pwm1_n ^ {8{i1}};
  wire [11:0] bin2bcd1_bcd; bin2bcd bin2bcd1 (.clk(clk), .b(wbin2bcd1_in), .bcd(bin2bcd1_bcd));
  wire [7:0] bin2bcd1_n; assign bin2bcd1_n = bin2bcd1_bcd[7:0];
  wire [7:0] base2; assign base2 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_rx2_in; assign wuart_rx2_in = base2 ^ {8{i2}};
  wire [7:0] uart_rx2_d; wire uart_rx2_v; uart_rx #(.DIV(12)) uart_rx2 (.clk(clk), .rx(i1), .d(uart_rx2_d), .v(uart_rx2_v));
  wire [7:0] uart_rx2_n; assign uart_rx2_n = uart_rx2_d;
  wire [7:0] wfifo2_in; assign wfifo2_in = uart_rx2_n ^ {8{i0}};
  wire [7:0] fifo2_d; wire fifo2_f, fifo2_e; fifo #(.AW(8)) fifo2 (.clk(clk), .di(wfifo2_in), .we(i1), .re(i2), .dout(fifo2_d), .full(fifo2_f), .empty(fifo2_e));
  wire [7:0] fifo2_n; assign fifo2_n = fifo2_d;
  wire [7:0] wpwm2_in; assign wpwm2_in = fifo2_n ^ {8{i1}};
  wire pwm2_o; pwm pwm2 (.clk(clk), .duty(wpwm2_in), .o(pwm2_o));
  wire [7:0] pwm2_n; assign pwm2_n = {8{pwm2_o}}^wpwm2_in;
  wire [7:0] wbin2bcd2_in; assign wbin2bcd2_in = pwm2_n ^ {8{i2}};
  wire [11:0] bin2bcd2_bcd; bin2bcd bin2bcd2 (.clk(clk), .b(wbin2bcd2_in), .bcd(bin2bcd2_bcd));
  wire [7:0] bin2bcd2_n; assign bin2bcd2_n = bin2bcd2_bcd[7:0];
  assign o0 = uart_rx0_v;
  assign o1 = fifo0_f;
  assign o2 = fifo0_e;
  assign o3 = pwm0_o;
  assign o4 = bin2bcd0_bcd[0];
  assign o5 = bin2bcd0_bcd[5];
  assign o6 = bin2bcd0_bcd[11];
  assign o7 = uart_rx1_v;
  assign o8 = fifo1_f;
  assign o9 = fifo1_e;
  assign o10 = pwm1_o;
  assign o11 = bin2bcd1_bcd[0] ^ bin2bcd1_bcd[5] ^ bin2bcd1_bcd[11] ^ uart_rx2_v ^ fifo2_f ^ fifo2_e ^ pwm2_o ^ bin2bcd2_bcd[0] ^ bin2bcd2_bcd[5] ^ bin2bcd2_bcd[11];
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

module bin2bcd (input clk, input [7:0] b, output reg [11:0] bcd);
  integer i; reg [19:0] t;
  always @(posedge clk) begin t = {12'b0, b}; for (i = 0; i < 8; i = i + 1) begin
    if (t[11:8] >= 5) t[11:8] = t[11:8] + 3; if (t[15:12] >= 5) t[15:12] = t[15:12] + 3; if (t[19:16] >= 5) t[19:16] = t[19:16] + 3; t = t << 1; end bcd <= t[19:8]; end
endmodule
