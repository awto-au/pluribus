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
  wire [7:0] wfsm0_in; assign wfsm0_in = uart_rx0_n ^ {8{i2}};
  wire [2:0] fsm0_st; wire fsm0_y; fsm fsm0 (.clk(clk), .a(wfsm0_in[0]), .b(wfsm0_in[1]), .st(fsm0_st), .y(fsm0_y));
  wire [7:0] fsm0_n; assign fsm0_n = {fsm0_st,wfsm0_in[4:0]};
  wire [7:0] base1; assign base1 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_tx1_in; assign wuart_tx1_in = base1 ^ {8{i1}};
  wire uart_tx1_o, uart_tx1_b; uart_tx #(.DIV(8)) uart_tx1 (.clk(clk), .d(wuart_tx1_in), .go(i0), .tx(uart_tx1_o), .busy(uart_tx1_b));
  wire [7:0] uart_tx1_n; assign uart_tx1_n = {uart_tx1_o,uart_tx1_b,wuart_tx1_in[5:0]};
  wire [7:0] wuart_rx1_in; assign wuart_rx1_in = uart_tx1_n ^ {8{i2}};
  wire [7:0] uart_rx1_d; wire uart_rx1_v; uart_rx #(.DIV(8)) uart_rx1 (.clk(clk), .rx(i2), .d(uart_rx1_d), .v(uart_rx1_v));
  wire [7:0] uart_rx1_n; assign uart_rx1_n = uart_rx1_d;
  wire [7:0] wfsm1_in; assign wfsm1_in = uart_rx1_n ^ {8{i0}};
  wire [2:0] fsm1_st; wire fsm1_y; fsm fsm1 (.clk(clk), .a(wfsm1_in[0]), .b(wfsm1_in[1]), .st(fsm1_st), .y(fsm1_y));
  wire [7:0] fsm1_n; assign fsm1_n = {fsm1_st,wfsm1_in[4:0]};
  wire [7:0] base2; assign base2 = {i0,i1,i2,i0,i1,i2,i0,i1};
  wire [7:0] wuart_tx2_in; assign wuart_tx2_in = base2 ^ {8{i2}};
  wire uart_tx2_o, uart_tx2_b; uart_tx #(.DIV(12)) uart_tx2 (.clk(clk), .d(wuart_tx2_in), .go(i0), .tx(uart_tx2_o), .busy(uart_tx2_b));
  wire [7:0] uart_tx2_n; assign uart_tx2_n = {uart_tx2_o,uart_tx2_b,wuart_tx2_in[5:0]};
  wire [7:0] wuart_rx2_in; assign wuart_rx2_in = uart_tx2_n ^ {8{i0}};
  wire [7:0] uart_rx2_d; wire uart_rx2_v; uart_rx #(.DIV(12)) uart_rx2 (.clk(clk), .rx(i2), .d(uart_rx2_d), .v(uart_rx2_v));
  wire [7:0] uart_rx2_n; assign uart_rx2_n = uart_rx2_d;
  wire [7:0] wfsm2_in; assign wfsm2_in = uart_rx2_n ^ {8{i1}};
  wire [2:0] fsm2_st; wire fsm2_y; fsm fsm2 (.clk(clk), .a(wfsm2_in[0]), .b(wfsm2_in[1]), .st(fsm2_st), .y(fsm2_y));
  wire [7:0] fsm2_n; assign fsm2_n = {fsm2_st,wfsm2_in[4:0]};
  assign o0 = uart_tx0_o;
  assign o1 = uart_tx0_b;
  assign o2 = uart_rx0_v;
  assign o3 = fsm0_y;
  assign o4 = uart_tx1_o;
  assign o5 = uart_tx1_b;
  assign o6 = uart_rx1_v;
  assign o7 = fsm1_y;
  assign o8 = uart_tx2_o;
  assign o9 = uart_tx2_b;
  assign o10 = uart_rx2_v;
  assign o11 = fsm2_y;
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

module fsm (input clk, input a, input b, output reg [2:0] st, output y);
  always @(posedge clk) case (st)
    0: st <= a ? 1 : 0; 1: st <= b ? 2 : (a ? 1 : 0); 2: st <= a ? 3 : 4; 3: st <= b ? 5 : 2; 4: st <= a ^ b ? 5 : 0; 5: st <= 6; 6: st <= a ? 7 : 0; default: st <= 0;
  endcase
  assign y = (st == 5) | (st == 7);
endmodule
